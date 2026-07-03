#!/usr/bin/env python3
"""wa-multiagent: generalized WhatsApp bridge lane patcher.

Reads router.yaml, patches bridge.js with per-lane queues + endpoints.
Idempotent: uses config hash markers to detect and skip or update.

Exit codes:
  0  = patch applied or already current
  1  = bridge.js not found
  2  = anchor 1 (messageQueue) missing — bridge.js shape changed
  3  = anchor 2 (push site) missing — bridge.js shape changed
  4  = anchor 3 (/messages endpoint) missing — bridge.js shape changed
  5  = router.yaml parse error
  6  = lane overlap detected (sender in multiple lanes)
"""
from __future__ import annotations

import json
import os
import re
import sys
import hashlib
from pathlib import Path

# ── paths ──────────────────────────────────────────────────────────────
_HERE = Path(__file__).resolve().parent
_PLUGIN = _HERE.parent
_DEFAULT_ROUTER = _PLUGIN / "router.yaml"
_BRIDGE = Path(
    os.environ.get(
        "WA_BRIDGE_JS",
        "/Users/eliserver/.hermes/hermes-agent/scripts/whatsapp-bridge/bridge.js",
    )
)


def _load_config(path: Path) -> dict:
    import yaml
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"ROUTER PARSE ERROR: {exc}", file=sys.stderr)
        sys.exit(5)
    if not raw or not isinstance(raw, dict):
        print("ROUTER EMPTY OR NOT A DICT", file=sys.stderr)
        sys.exit(5)
    lanes = raw.get("lanes") or {}
    if not isinstance(lanes, dict):
        print("lanes: not a dict", file=sys.stderr)
        sys.exit(5)
    return raw


def _validate_lanes(lanes: dict[str, dict]) -> dict:
    """Check no sender appears in >1 lane. Return senders->lane map."""
    mapping: dict[str, str] = {}
    for name, cfg in lanes.items():
        for s in (cfg.get("senders") or []):
            s = re.sub(r"^\+", "", str(s).strip()).split("@")[0].split(":")[0]
            if s in mapping:
                print(f"OVERLAP: sender {s} in lanes {mapping[s]} AND {name}", file=sys.stderr)
                sys.exit(6)
            mapping[s] = name
    return mapping


def _config_hash(lanes: dict[str, dict]) -> str:
    """Stable hash of the lane config for idempotency markers."""
    normalized = json.dumps(lanes, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(normalized.encode()).hexdigest()[:16]


def _generate_js(lanes: dict[str, dict], hash_val: str, auth_token: str = "") -> dict[str, str]:
    """Generate the three JS patch blocks. Return dict with anchor keys."""
    lane_names = sorted(lanes.keys())

    # ── Block 1: after messageQueue/MAX_QUEUE_SIZE ──────────────────
    sender_map = _validate_lanes(lanes)
    # Build per-lane sender arrays as JS
    lane_senders_js = []
    for name in lane_names:
        senders = lanes[name].get("senders", [])
        arr = ", ".join(repr(s) for s in senders)
        lane_senders_js.append(f"  {name}: [{arr}]")
    lane_map_var = "{ " + ",\n".join(lane_senders_js) + " }"

    block1 = f"""
// ═══════════════════════════════════════════════════════════════════════
// wa-multiagent lanes — auto-generated  (hash: {hash_val})
// ═══════════════════════════════════════════════════════════════════════
// Per-sender profile routing. Config: ~/.hermes/profiles/shiro/plugins/wa-multiagent/router.yaml
const LANE_SENDERS = {lane_map_var};
const AUTH_TOKEN = {repr(auth_token)};
const laneQueues = {{}};
for (const k of Object.keys(LANE_SENDERS)) {{ laneQueues[k] = []; }}
const _bareId = (jid) => String(jid || '').trim().replace(/^\\+/, '').split(':')[0].split('@')[0];
const _laneFor = (event) => {{
  const cands = [event.chatId, event.from, event.senderId, event.participant];
  for (const c of cands) {{
    if (!c) continue;
    const bid = _bareId(c);
    for (const [lane, senders] of Object.entries(LANE_SENDERS)) {{
      if (senders.includes(bid)) return lane;
    }}
  }}
  return null;
}};
"""

    # ── Block 2: replaced push site ──────────────────────────────────
    max_q = int(os.environ.get("WA_MAX_QUEUE_SIZE", "100"))
    block2_push_cases = "\n".join(
        f"    case '{name}': laneQueues['{name}'].push(event); if (laneQueues['{name}'].length > {max_q}) {{ laneQueues['{name}'].shift(); }} break;"
        for name in lane_names
    )
    block2 = f"""      const lane = _laneFor(event);
      if (lane) {{
        switch (lane) {{{block2_push_cases}
          default: messageQueue.push(event); break;
        }}
      }} else {{
        messageQueue.push(event);
      }}
      if (messageQueue.length > {max_q}) {{ messageQueue.shift(); }}
"""

    # ── Block 3: per-lane /messages-<lane> endpoints ──────────────────
    lane_endpoints = "\n".join(
        f"""
app.get('/messages-{name}', (req, res) => {{
  const msgs = laneQueues['{name}'].splice(0, laneQueues['{name}'].length);
  res.json(msgs);
}});
"""
        for name in lane_names
    )
    block3 = f"{lane_endpoints}"

    return {
        "hash": hash_val,
        "block1": block1,
        "block2": block2,
        "block3": block3,
        "lane_names": lane_names,
        "auth_token": auth_token,
    }


def _patch_file(bridge_path: Path, blocks: dict[str, str]) -> int:
    """Apply blocks to bridge.js. Returns exit code."""
    src = bridge_path.read_text(encoding="utf-8")

    # ── Detect existing patch ──────────────────────────────────────────
    existing_hash = None
    m = re.search(r"hash:\s*([a-f0-9]{16})", src)
    if m:
        existing_hash = m.group(1)
        if existing_hash == blocks["hash"]:
            print(f"Patch already current (hash: {blocks['hash']}).")
            # Syntax check
            import subprocess
            r = subprocess.run(["node", "--check", str(bridge_path)], capture_output=True, text=True)
            if r.returncode != 0:
                print(f"NODE SYNTAX ERROR:\\n{r.stderr}", file=sys.stderr)
                return 7
            print("Syntax OK.")
            return 0
        print(f"Config changed (old hash: {existing_hash}, new: {blocks['hash']}). Restoring pristine bridge.js first.")

    # ── Anchors ────────────────────────────────────────────────────────
    anchor1 = "const messageQueue = [];\nconst MAX_QUEUE_SIZE = 100;"
    anchor2 = "messageQueue.push(event);\n      if (messageQueue.length > MAX_QUEUE_SIZE) {\n        messageQueue.shift();\n      }"
    anchor3 = "app.get('/messages', (req, res) => {\n  const msgs = messageQueue.splice(0, messageQueue.length);\n  res.json(msgs);\n});"

    if anchor1 not in src:
        print("ERROR: anchor 1 (messageQueue/MAX_QUEUE_SIZE) not found. bridge.js shape changed.", file=sys.stderr)
        return 2
    if anchor2 not in src:
        print("ERROR: anchor 2 (push site) not found. bridge.js shape changed.", file=sys.stderr)
        return 3
    if anchor3 not in src:
        print("ERROR: anchor 3 (/messages endpoint) not found. bridge.js shape changed.", file=sys.stderr)
        return 4

    # Remove existing patch markers and injected blocks if present
    if existing_hash:
        # Remove wa-multiagent section: from BEGIN marker to END marker
        src = re.sub(r"// ════════════ wa-multiagent lanes.*?// ════════════ end wa-multiagent\n", "", src, flags=re.DOTALL)
        # Remove lane endpoints
        for name in blocks.get("lane_names", []):
            src = re.sub(
                rf"app\.get\('/messages-{re.escape(name)}'.*?\);\n",
                "",
                src,
            )

    # ── Apply block 1: after anchor1 ──────────────────────────────────
    src = src.replace(anchor1, anchor1 + blocks["block1"], 1)

    # ── Apply block 2: replace push site ──────────────────────────────
    # Need to find the exact indented push block matching anchor2
    # The anchor is inside an if/else block. We need the full surrounding lines.
    # Search for a line containing messageQueue.push(event); with the MAX_QUEUE_SIZE check
    push_re = re.compile(r"^\s+messageQueue\.push\(event\);\n\s+if\s*\(messageQueue\.length\s*>\s*MAX_QUEUE_SIZE\)\s*\{", re.MULTILINE)
    push_match = push_re.search(src)
    if not push_match:
        print("ERROR: push site regex not matched. bridge.js shape changed.", file=sys.stderr)
        return 3

    # Find the full block: from push line up to and including the close brace of the if block
    push_start = push_match.start()
    # Find the closing brace of the max_q check
    # After the push line, there should be an if statement with a body
    # messageQueue.push(event);
    # if (messageQueue.length > MAX_QUEUE_SIZE) {
    #   messageQueue.shift();
    # }
    # We look for this pattern and replace it with the lane routing
    push_block_re = re.compile(
        r"messageQueue\.push\(event\);\n"
        r"\s+if\s*\(messageQueue\.length\s*>\s*MAX_QUEUE_SIZE\)\s*\{\n"
        r"\s+messageQueue\.shift\(\);\n"
        r"\s+\}"
    )
    push_block = push_block_re.search(src)
    if not push_block:
        print("ERROR: push block regex not matched. bridge.js shape changed.", file=sys.stderr)
        return 3

    # Get the indentation of the push line
    push_line_start = src.rfind("\n", 0, push_block.start()) + 1
    indent = src[push_line_start:push_block.start()]
    indented_block2 = ""
    for line in blocks["block2"].splitlines(keepends=True):
        if line.strip():
            indented_block2 += indent + line
        else:
            indented_block2 += "\n"

    src = src[:push_block.start()] + indented_block2 + src[push_block.end():]

    # ── Apply block 3: after /messages endpoint ──────────────────────
    # Find the /messages endpoint and add lane endpoints after it
    msg_endpoint_re = re.compile(
        r"app\.get\('/messages',.*?\);\n\}",
        re.DOTALL
    )
    msg_match = msg_endpoint_re.search(src)
    if not msg_match:
        print("ERROR: /messages endpoint regex not matched.", file=sys.stderr)
        return 4

    # Insert lane endpoints after the /messages endpoint closing brace
    endpoint_end = msg_match.end()
    lane_block = "\n"
    for line in blocks["block3"].splitlines():
        lane_block += line + "\n"

    # Add end marker
    lane_block += f"// ════════════ end wa-multiagent — hash: {blocks['hash']} ════════════\n"

    src = src[:endpoint_end+1] + lane_block + src[endpoint_end+1:]

    # ── Write ──────────────────────────────────────────────────────────
    bridge_path.write_text(src, encoding="utf-8")
    print(f"Patch applied (hash: {blocks['hash']}).")

    # Syntax check
    import subprocess
    r = subprocess.run(["node", "--check", str(bridge_path)], capture_output=True, text=True)
    if r.returncode != 0:
        print(f"NODE SYNTAX ERROR:\\n{r.stderr}", file=sys.stderr)
        return 7
    print("Syntax OK.")
    return 0


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Apply wa-multiagent lane patch to bridge.js")
    ap.add_argument("--config", default=str(_DEFAULT_ROUTER), help="Path to router.yaml")
    ap.add_argument("--bridge", default=str(_BRIDGE), help="Path to bridge.js")
    args = ap.parse_args()

    config_path = Path(args.config)
    bridge_path = Path(args.bridge)

    if not config_path.exists():
        print(f"Config not found: {config_path}", file=sys.stderr)
        return 5
    if not bridge_path.exists():
        print(f"Bridge not found: {bridge_path}", file=sys.stderr)
        return 1

    config = _load_config(config_path)
    lanes = config.get("lanes", {})
    if not lanes:
        print("No lanes configured in router.yaml — nothing to patch.")
        return 0

    auth_token = config.get("auth_token") or os.environ.get("WA_AUTH_TOKEN", "")

    hash_val = _config_hash(lanes)
    blocks = _generate_js(lanes, hash_val, auth_token)

    return _patch_file(bridge_path, blocks)


if __name__ == "__main__":
    sys.exit(main())
