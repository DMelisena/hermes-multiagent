"""Background per-chat executor for wa-multiagent.

enqueue() returns immediately and MUST NOT block the gateway thread. Jobs are
serialized per chat_id (single-flight) so a profile's --continue session stays
coherent; different chat_ids run concurrently. All work is wrapped so a worker
thread never crashes silently — everything is logged.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERMES_BIN = "/Users/eliserver/.local/bin/hermes"
ANDORINA_SEND = Path("/Users/eliserver/.hermes/skills/messaging/andorina/scripts/send.py")
LOG_PATH = Path("/Users/eliserver/.hermes/logs/wa_multiagent.log")
DEFAULT_BRIDGE_URL = "http://127.0.0.1:3001"
AGENT_TIMEOUT = 600
SEND_TIMEOUT = 180
SESSION_DIR = Path("/Users/eliserver/.hermes/whatsapp/session")

PROMPT_INSTRUCTION = (
    "Reply in the same language the user used. Keep it concise and useful. "
    "Never mention routing, bridges, or profiles."
)

# Single shared pool; per-chat serialization is enforced by per-chat locks.
_executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="wa-multiagent")
_locks_master = threading.Lock()
_chat_locks: dict[str, threading.Lock] = {}


def log(msg: str) -> None:
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {msg}\n")
    except Exception:
        pass


def bare_id(v) -> str:
    return str(v or "").strip().lstrip("+").split(":", 1)[0].split("@", 1)[0]


def _resolve_send_jid(chat_id: str) -> str:
    """Resolve a chat_id into a JID send.py will accept.

    Group chats (@g.us) pass through. Anything else (@lid, @s.whatsapp.net,
    bare phone) is normalised to <phone>@s.whatsapp.net. For @lid privacy ids
    we walk the lid-mapping session files (same logic as router._lid_aliases)
    until we find a numeric id that is not the lid itself — that is the phone.
    Falls back to the bare id when no mapping resolves.
    """
    raw = (chat_id or "").strip()
    if raw.endswith("@g.us"):
        return raw
    if raw.endswith("@s.whatsapp.net"):
        return raw

    bare = bare_id(raw)
    if not bare:
        return raw

    is_lid = raw.endswith("@lid")
    phone = bare
    if is_lid:
        # Walk mappings: lid -> phone via lid-mapping-<lid>_reverse.json,
        # then verify with the forward file lid-mapping-<phone>.json.
        resolved: set = set()
        queue = [bare]
        candidates: list[str] = []
        while queue:
            cur = queue.pop()
            if not cur or cur in resolved:
                continue
            resolved.add(cur)
            candidates.append(cur)
            for suffix in ("_reverse", ""):
                f = SESSION_DIR / f"lid-mapping-{cur}{suffix}.json"
                try:
                    if f.exists():
                        val = bare_id(json.loads(f.read_text(encoding="utf-8")))
                        if val and val not in resolved:
                            queue.append(val)
                except Exception:
                    continue
        # Prefer any candidate that isn't the original lid.
        for c in candidates:
            if c != bare:
                phone = c
                break

    return f"{phone}@s.whatsapp.net"


def _chat_lock(chat_id: str) -> threading.Lock:
    with _locks_master:
        lock = _chat_locks.get(chat_id)
        if lock is None:
            lock = threading.Lock()
            _chat_locks[chat_id] = lock
        return lock


def session_name_for(profile: str, chat_id: str) -> str:
    return "wa-" + profile + "-" + re.sub(r"[^A-Za-z0-9]", "_", bare_id(chat_id) or "unknown")


def clean_reply(raw: str) -> str:
    lines = []
    for line in (raw or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("session_id:"):
            continue
        if "tirith security scanner" in s:
            continue
        if re.match(r"^\[?\d{2}:\d{2}:\d{2}\]?", s):
            continue
        lines.append(line.rstrip())
    return "\n".join(lines).strip() or "I'm online, but my last reply came back empty. Please send that again."


def _run_agent(profile: str, prompt: str, session_name: str, bridge_url: str) -> str:
    env = os.environ.copy()
    env["HERMES_PROFILE"] = profile
    env["HERMES_HOME"] = f"/Users/eliserver/.hermes/profiles/{profile}"
    env["WHATSAPP_BRIDGE_URL"] = bridge_url

    def invoke(use_continue: bool):
        cmd = [HERMES_BIN, "-p", profile, "chat", "-q", prompt, "-Q"]
        if use_continue:
            cmd += ["--continue", session_name]
        return subprocess.run(
            cmd, cwd="/Users/eliserver", env=env, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=AGENT_TIMEOUT,
        )

    try:
        proc = invoke(True)
        if proc.returncode != 0 and "No session found matching" in (proc.stdout or ""):
            log(f"continue_missing profile={profile} session={session_name} -> fresh")
            proc = invoke(False)
        if proc.returncode != 0:
            log(f"agent_nonzero profile={profile} code={proc.returncode} out={(proc.stdout or '')[-800:]!r}")
            return "I hit an error just now. Please try again in a bit."
        return clean_reply(proc.stdout)
    except subprocess.TimeoutExpired:
        log(f"agent_timeout profile={profile} session={session_name}")
        return "That took too long to process. Please resend a shorter message."
    except Exception as exc:
        log(f"agent_exception profile={profile} {type(exc).__name__}: {exc}")
        return "I hit an error just now. Please try again in a bit."


def _send_reply(chat_id: str, text: str, bridge_url: str) -> int:
    env = os.environ.copy()
    env["WHATSAPP_BRIDGE_URL"] = bridge_url
    send_jid = _resolve_send_jid(chat_id)
    if send_jid != chat_id:
        log(f"send_resolve chat_id={chat_id} -> {send_jid}")
    try:
        proc = subprocess.run(
            [sys.executable, str(ANDORINA_SEND), "message", send_jid, text],
            cwd=str(ANDORINA_SEND.parent), env=env, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=SEND_TIMEOUT,
        )
        log(f"send chat_id={chat_id} jid={send_jid} code={proc.returncode} out={(proc.stdout or '')[-300:]!r}")
        return proc.returncode
    except Exception as exc:
        log(f"send_exception chat_id={chat_id} {type(exc).__name__}: {exc}")
        return 1


def _job(profile: str, chat_id: str, text: str) -> None:
    lock = _chat_lock(chat_id)
    with lock:  # single-flight per chat_id
        try:
            bridge_url = os.environ.get("WHATSAPP_BRIDGE_URL", DEFAULT_BRIDGE_URL)
            session_name = session_name_for(profile, chat_id)
            body = (text or "").strip()
            if not body:
                body = "[The user sent a non-text WhatsApp message. Ask them to describe it or resend as text if it matters.]"
            prompt = f"{PROMPT_INSTRUCTION}\n\nUser says:\n{body}"
            log(f"job_start profile={profile} chat_id={chat_id} session={session_name}")
            reply = _run_agent(profile, prompt, session_name, bridge_url)
            _send_reply(chat_id, reply, bridge_url)
            log(f"job_done profile={profile} chat_id={chat_id}")
        except Exception as exc:
            log(f"job_exception profile={profile} chat_id={chat_id} {type(exc).__name__}: {exc}")


def enqueue(profile: str, chat_id: str, text: str) -> None:
    """Submit a routing job; returns immediately (non-blocking)."""
    try:
        _executor.submit(_job, profile, chat_id, text)
        log(f"enqueue profile={profile} chat_id={chat_id}")
    except Exception as exc:
        log(f"enqueue_exception profile={profile} chat_id={chat_id} {type(exc).__name__}: {exc}")
