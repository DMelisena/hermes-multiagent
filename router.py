"""Router for wa-multiagent: map inbound WhatsApp senders to per-profile lanes.

The pre_gateway_dispatch hook fires for every inbound gateway message. We only
act on WhatsApp messages whose bare sender id matches a lane in router.yaml.
On a match we enqueue a background job (single-flight per chat) and tell the
gateway to skip its default handling; the worker owns the reply.

FAIL-OPEN: any internal error returns None so the default gateway still
handles the message. We never raise and never silently drop a message.
"""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

ROUTER_YAML = Path(__file__).parent / "router.yaml"

# WhatsApp session dir holding lid-mapping-<id>.json / -_reverse.json files
# that translate between @lid privacy ids and real phone numbers. Mirrors the
# bridge's allowlist.js resolver so the router can match @lid senders too.
SESSION_DIR = Path("/Users/eliserver/.hermes/whatsapp/session")

# Module-level cache of the bare-id -> profile map, keyed by router.yaml mtime.
_cache_lock = threading.Lock()
_cache_mtime: float | None = None
_sender_map: dict[str, str] = {}


def bare_id(v) -> str:
    return str(v or "").strip().lstrip("+").split(":", 1)[0].split("@", 1)[0]


def _lid_aliases(bare: str, session_dir: Path) -> set:
    """Resolve a bare WhatsApp id to all known aliases by walking the
    lid-mapping session files in both directions (lid<->phone). Mirrors the
    bridge's allowlist.js expandWhatsAppIdentifiers so @lid senders match a
    phone-number lane. Returns at least {bare}; never raises.
    """
    resolved: set = set()
    queue = [bare]
    while queue:
        cur = queue.pop()
        if not cur or cur in resolved:
            continue
        resolved.add(cur)
        for suffix in ("", "_reverse"):
            f = session_dir / f"lid-mapping-{cur}{suffix}.json"
            try:
                if f.exists():
                    val = bare_id(json.loads(f.read_text(encoding="utf-8")))
                    if val and val not in resolved:
                        queue.append(val)
            except Exception:
                continue
    return resolved


def _load_sender_map() -> dict[str, str]:
    """Return {bare_sender_id: profile}, reloading when router.yaml changes."""
    global _cache_mtime, _sender_map
    try:
        mtime = ROUTER_YAML.stat().st_mtime
    except OSError:
        return {}
    with _cache_lock:
        if _cache_mtime == mtime and _sender_map:
            return _sender_map
        import yaml
        with ROUTER_YAML.open("r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
        mapping: dict[str, str] = {}
        lanes = (cfg.get("lanes") or {})
        for _lane_name, lane in lanes.items():
            if not isinstance(lane, dict):
                continue
            profile = lane.get("profile")
            if not profile:
                continue
            for sender in (lane.get("senders") or []):
                key = bare_id(sender)
                if key:
                    mapping[key] = profile
        _sender_map = mapping
        _cache_mtime = mtime
        return _sender_map


def pre_gateway_dispatch(event, **kwargs):
    """Hook entrypoint. Returns dict|None; never raises (fail-open)."""
    try:
        platform = getattr(event.source, "platform", None)
        pv = getattr(platform, "value", platform)
        if pv != "whatsapp":
            return None

        sender_map = _load_sender_map()

        # Prefer user_id, fall back to chat_id. For @lid privacy ids the bare
        # form is the lid, not the phone — resolve via lid-mapping files and
        # try every alias against the phone-number lane map.
        profile = None
        for raw in (getattr(event.source, "user_id", None),
                    getattr(event.source, "chat_id", None)):
            bare = bare_id(raw)
            if not bare:
                continue
            if bare in sender_map:
                profile = sender_map[bare]
                break
            for alias in _lid_aliases(bare, SESSION_DIR):
                if alias in sender_map:
                    profile = sender_map[alias]
                    break
            if profile:
                break
        if not profile:
            return None  # MISS — default gateway handles it normally

        from . import worker
        worker.enqueue(profile=profile, chat_id=event.source.chat_id, text=event.text)
        return {"action": "skip", "reason": f"wa-multiagent lane -> {profile}"}
    except Exception as exc:
        logger.error("wa-multiagent pre_gateway_dispatch failed: %s: %s",
                     type(exc).__name__, exc)
        return None
