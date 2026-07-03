#!/bin/bash
# Re-apply the Io WhatsApp routing patch to bridge.js.
# `hermes update` can overwrite scripts/whatsapp-bridge/bridge.js and wipe the
# per-sender routing. Run this script after any update to restore it.
# Idempotent: detects an existing patch and exits cleanly.
set -euo pipefail

BRIDGE="/Users/eliserver/.hermes/hermes-agent/scripts/whatsapp-bridge/bridge.js"
GHINA="6287751307448"

if [[ ! -f "$BRIDGE" ]]; then
  echo "ERROR: bridge.js not found at $BRIDGE" >&2
  exit 1
fi

if grep -q "IO_ROUTED_IDS" "$BRIDGE"; then
  echo "Patch already present in bridge.js — nothing to do."
  node --check "$BRIDGE" && echo "Syntax OK."
  exit 0
fi

python3 - "$BRIDGE" "$GHINA" <<'PYEOF'
import sys
from pathlib import Path

bridge_path = Path(sys.argv[1])
ghina = sys.argv[2]
src = bridge_path.read_text(encoding="utf-8")

# 1) Declare ioQueue + router helpers right after messageQueue/MAX_QUEUE_SIZE.
anchor1 = "const messageQueue = [];\nconst MAX_QUEUE_SIZE = 100;"
block1 = anchor1 + f"""

// ── Klerik: per-sender profile routing (Io ⇽ Ghina) ──────────────────
const IO_ROUTED_IDS = new Set(['{ghina}']);
const ioQueue = [];
function _bareId(jid) {{
  return String(jid || '')
    .trim()
    .replace(/^\\+/, '')
    .split(':')[0]
    .split('@')[0];
}}
function _isIoRouted(event) {{
  const cands = [event.chatId, event.from, event.senderId, event.participant];
  for (const c of cands) {{
    if (c && IO_ROUTED_IDS.has(_bareId(c))) return true;
  }}
  return false;
}}"""
if anchor1 not in src:
    print("ERROR: messageQueue anchor not found; bridge.js shape changed. Patch manually.", file=sys.stderr)
    sys.exit(2)
src = src.replace(anchor1, block1, 1)

# 2) Fork the push site.
anchor2 = """      messageQueue.push(event);
      if (messageQueue.length > MAX_QUEUE_SIZE) {
        messageQueue.shift();
      }"""
block2 = """      if (_isIoRouted(event)) {
        ioQueue.push(event);
        if (ioQueue.length > MAX_QUEUE_SIZE) {
          ioQueue.shift();
        }
      } else {
        messageQueue.push(event);
        if (messageQueue.length > MAX_QUEUE_SIZE) {
          messageQueue.shift();
        }
      }"""
if anchor2 not in src:
    print("ERROR: messageQueue.push anchor not found; bridge.js shape changed. Patch manually.", file=sys.stderr)
    sys.exit(3)
src = src.replace(anchor2, block2, 1)

# 3) Add /messages-io endpoint after /messages.
anchor3 = """app.get('/messages', (req, res) => {
  const msgs = messageQueue.splice(0, messageQueue.length);
  res.json(msgs);
});"""
block3 = anchor3 + """

// Klerik: private lane for io-routed senders (drained by io-poller only).
app.get('/messages-io', (req, res) => {
  const msgs = ioQueue.splice(0, ioQueue.length);
  res.json(msgs);
});"""
if anchor3 not in src:
    print("ERROR: /messages endpoint anchor not found; bridge.js shape changed. Patch manually.", file=sys.stderr)
    sys.exit(4)
src = src.replace(anchor3, block3, 1)

bridge_path.write_text(src, encoding="utf-8")
print("Patch applied to bridge.js.")
PYEOF

node --check "$BRIDGE" && echo "Syntax OK."
echo "Done. Restart the bridge to load the patch:"
echo "  hermes -p default gateway stop && pkill -f 'whatsapp-bridge/bridge.js'; hermes -p default gateway start"
