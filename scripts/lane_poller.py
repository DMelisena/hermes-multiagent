#!/usr/bin/env python3
"""Io WhatsApp poller — drains the bridge's private /messages-io lane.

The patched WhatsApp bridge (scripts/whatsapp-bridge/bridge.js) diverts
messages from io-routed senders (e.g. Ghina 6287751307448) into a separate
queue exposed at GET /messages-io. The default Hermes gateway never sees
them. This daemon polls that lane, runs the `io` profile one-shot per
message, and replies through the same bridge's POST /send.

Run as a launchd background service. Single-flight per chat: messages from
the same chat are processed sequentially so Io's --continue session stays
coherent.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path

BRIDGE_URL = os.environ.get("WHATSAPP_BRIDGE_URL", "http://127.0.0.1:3001")
HERMES_BIN = "/Users/eliserver/.local/bin/hermes"
ANDORINA_SEND = Path("/Users/eliserver/.hermes/skills/messaging/andorina/scripts/send.py")
LOG_PATH = Path("/Users/eliserver/.hermes/logs/io_whatsapp_poller.log")
POLL_INTERVAL = 2.0
IO_TIMEOUT = 600
SEND_TIMEOUT = 180


def log(msg: str) -> None:
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {msg}\n")
    except Exception:
        pass


def bare_id(value: str) -> str:
    return str(value or "").strip().replace("+", "", 1).split(":", 1)[0].split("@", 1)[0]


def session_name_for(chat_id: str) -> str:
    return "whatsapp-io-" + re.sub(r"[^A-Za-z0-9]", "_", bare_id(chat_id) or "unknown")


def poll_once() -> list:
    req = urllib.request.Request(
        f"{BRIDGE_URL}/messages-io",
        headers={"Host": "127.0.0.1"},
    )
    try:
        with urllib.request.urlopen(req, timeout=35) as r:
            data = json.loads(r.read().decode("utf-8"))
            return data if isinstance(data, list) else []
    except urllib.error.URLError as exc:
        log(f"poll_url_error {exc}")
        return []
    except Exception as exc:
        log(f"poll_error {type(exc).__name__}: {exc}")
        return []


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
    return "\n".join(lines).strip() or "Aku online, tapi jawabanku tadi kosong. Coba kirim lagi ya."


def run_io(prompt: str, session_name: str) -> str:
    env = os.environ.copy()
    env["HERMES_PROFILE"] = "io"
    env["HERMES_HOME"] = "/Users/eliserver/.hermes/profiles/io"
    env["WHATSAPP_BRIDGE_URL"] = BRIDGE_URL

    def invoke(use_continue: bool):
        cmd = [HERMES_BIN, "-p", "io", "chat", "-q", prompt, "-Q"]
        if use_continue:
            cmd += ["--continue", session_name]
        return subprocess.run(
            cmd, cwd="/Users/eliserver", env=env, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=IO_TIMEOUT,
        )

    try:
        proc = invoke(True)
        if proc.returncode != 0 and "No session found matching" in (proc.stdout or ""):
            log(f"continue_missing {session_name} -> fresh")
            proc = invoke(False)
        if proc.returncode != 0:
            log(f"io_nonzero code={proc.returncode} out={proc.stdout[-800:]!r}")
            return "Io lagi error sebentar. Arya perlu cek log. Coba lagi nanti ya."
        return clean_reply(proc.stdout)
    except subprocess.TimeoutExpired:
        log("io_timeout")
        return "Io kepanjangan mikir. Coba kirim ulang lebih pendek ya."
    except Exception as exc:
        log(f"io_exception {type(exc).__name__}: {exc}")
        return "Io lagi error sebentar. Arya perlu cek log."


def send_reply(chat_id: str, text: str) -> int:
    env = os.environ.copy()
    env["WHATSAPP_BRIDGE_URL"] = BRIDGE_URL
    try:
        proc = subprocess.run(
            [sys.executable, str(ANDORINA_SEND), "message", chat_id, text],
            cwd=str(ANDORINA_SEND.parent), env=env, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=SEND_TIMEOUT,
        )
        log(f"send chat_id={chat_id} code={proc.returncode} out={proc.stdout[-300:]!r}")
        return proc.returncode
    except Exception as exc:
        log(f"send_exception {type(exc).__name__}: {exc}")
        return 1


def handle(event: dict) -> None:
    chat_id = event.get("chatId") or ""
    if not chat_id:
        log("skip_no_chat_id")
        return
    # Ignore our own outbound echoes if the bridge surfaces fromMe.
    if event.get("fromMe") is True:
        return
    text = (event.get("text") or event.get("body") or "").strip()
    mtype = event.get("mediaType") or event.get("type") or "text"
    if not text:
        text = f"[Ghina sent a non-text WhatsApp message: {mtype}. Ask her to describe it or resend as text if it matters.]"

    prompt = (
        "You are Io replying to Ghina over WhatsApp. "
        "Keep it short, concrete, ADHD-friendly, kind, useful. "
        "Reply in the same language Ghina used. "
        "Never mention routing, bridges, or profiles.\n\n"
        f"Ghina says:\n{text}"
    )
    reply = run_io(prompt, session_name_for(chat_id))
    send_reply(chat_id, reply)


def main() -> int:
    log(f"poller_start bridge={BRIDGE_URL}")
    while True:
        try:
            msgs = poll_once()
            for event in msgs:
                try:
                    handle(event)
                except Exception as exc:
                    log(f"handle_exception {type(exc).__name__}: {exc}")
        except Exception as exc:
            log(f"loop_exception {type(exc).__name__}: {exc}")
        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    raise SystemExit(main())
