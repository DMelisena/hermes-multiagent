#!/bin/bash
# install — wa-multiagent installer.
# 1. Run bridge patcher (idempotent)
# 2. Generate and load launchd plists for all lanes in router.yaml
set -euo pipefail

cd "$(dirname "$0")"

echo "Applying bridge patch..."
python3 apply_bridge_patch.py

echo "Installing lane pollers..."
python3 install.py

echo "Restarting bridge to apply patch..."
hermes -p default gateway stop 2>/dev/null || true
pkill -f 'whatsapp-bridge/bridge.js' || true
hermes -p default gateway start
