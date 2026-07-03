#!/usr/bin/env python3
"""install — install/uninstall launchd units for wa-multiagent lanes.

Usage:
    python3 install.py                    # install all lanes
    python3 install.py uninstall          # remove all lane units
    python3 install.py status             # show current lane units
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
import yaml

# ── paths ──────────────────────────────────────────────────────────────
_HERE = Path(__file__).resolve().parent
_PLUGIN = _HERE.parent
_ROUTER = _PLUGIN / "router.yaml"
_LANE_POLLER = Path(
    "/Users/eliserver/.hermes/skills/messaging/andorina/scripts/lane_poller.py"
)
_LAUNCH_AGENTS = Path.home() / "Library" / "LaunchAgents"

LABEL_PREFIX = "ai.hermes.wa-lane."


def _lane_plist_path(lane: str) -> Path:
    return _LAUNCH_AGENTS / f"{LABEL_PREFIX}{lane}.plist"


def _plist_xml(lane: str, lc: dict, python_bin: str) -> str:
    """Generate a launchd plist for a lane."""
    poller = str(_LANE_POLLER)
    log_path = Path(
        os.environ.get("WA_LOG_DIR", "/Users/eliserver/.hermes/logs")
    ) / f"lane_{lane}.log"

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple Computer//DTD PLIST 1.0//EN"
 "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>{LABEL_PREFIX}{lane}</string>

    <key>ProgramArguments</key>
    <array>
        <string>{python_bin}</string>
        <string>{poller}</string>
        <string>{lane}</string>
    </array>

    <key>EnvironmentVariables</key>
    <dict>
        <key>WHATSAPP_BRIDGE_URL</key>
        <string>http://127.0.0.1:3001</string>
        <key>WA_ROUTER_YAML</key>
        <string>{_ROUTER}</string>
        <key>WA_LOG_DIR</key>
        <string>/Users/eliserver/.hermes/logs</string>
        <key>WA_POLL_INTERVAL</key>
        <string>2.0</string>
        <key>WA_IO_TIMEOUT</key>
        <string>{lc.get("timeout_seconds", "600")}</string>
        <key>LOCALAPPDATA</key>
        <string>{Path.home() / ".local"}</string>
        <key>PATH</key>
        <string>/Users/eliserver/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
    </dict>

    <key>KeepAlive</key>
    <true/>

    <key>RunAtLoad</key>
    <true/>

    <key>StandardOutPath</key>
    <string>{log_path}</string>

    <key>StandardErrorPath</key>
    <string>{log_path}</string>

    <key>ThrottleInterval</key>
    <integer>5</integer>
</dict>
</plist>
"""


def _python_path() -> str:
    return sys.executable


def install_lane(lane: str, lc: dict) -> None:
    """Write and load a launchd plist for one lane."""
    plist_path = _lane_plist_path(lane)
    python_bin = _python_path()

    # Ensure the poller exists
    if not _LANE_POLLER.exists():
        print(f"WARNING: poller not found at {_LANE_POLLER}")
        print("Install Andorina lane_poller.py first.")

    _LAUNCH_AGENTS.mkdir(parents=True, exist_ok=True)
    plist_path.write_text(_plist_xml(lane, lc, python_bin), encoding="utf-8")

    # Load the unit
    result = subprocess.run(
        ["launchctl", "load", str(plist_path)],
        capture_output=True, text=True,
    )
    if result.returncode == 0:
        print(f"  ✓ {lane} loaded")
    else:
        print(f"  ✗ {lane} load failed: {result.stderr.strip()}")


def uninstall_lane(lane: str) -> None:
    """Unload and remove a lane plist."""
    plist_path = _lane_plist_path(lane)
    if plist_path.exists():
        subprocess.run(["launchctl", "unload", str(plist_path)],
                       capture_output=True)
        plist_path.unlink()
        print(f"  ✓ {lane} removed")
    else:
        print(f"  - {lane} not installed")


def status() -> int:
    """List installed lane launchd units."""
    result = subprocess.run(
        ["launchctl", "list"],
        capture_output=True, text=True,
    )
    lines = result.stdout.splitlines()
    lane_units = [ln for ln in lines if LABEL_PREFIX in ln]
    if lane_units:
        print("Active lane daemons:")
        for ln in lane_units:
            # Format: PID status label
            parts = ln.split()
            label = parts[-1] if len(parts) >= 2 else ln
            pid = parts[0] if parts[0] != "-" else "(not running)"
            status_code = parts[1] if len(parts) >= 2 else ""
            print(f"  {label.replace(LABEL_PREFIX, '')}: PID={pid}")
    else:
        print("No lane daemons running.")

    # Also check plist files on disk
    plists = list(_LAUNCH_AGENTS.glob(f"{LABEL_PREFIX}*.plist"))
    if plists:
        print(f"\nPlist files on disk: {len(plists)}")
        for p in plists:
            lane = p.stem.replace(LABEL_PREFIX, "")
            print(f"  {lane}: {p}")
    return 0


def main() -> int:
    action = sys.argv[1] if len(sys.argv) > 1 else "install"

    # Read config
    if not _ROUTER.exists():
        print(f"Config not found: {_ROUTER}", file=sys.stderr)
        return 1
    config = yaml.safe_load(_ROUTER.read_text(encoding="utf-8"))
    lanes = (config or {}).get("lanes", {})

    if action == "install":
        if not lanes:
            print("No lanes configured in router.yaml")
            return 0
        print("Installing lane daemons...")
        for name, lc in lanes.items():
            install_lane(name, lc)

    elif action == "uninstall":
        if not lanes:
            print("No lanes configured; checking for orphaned units...")
            # Remove any wa-lane plists found on disk
            for p in _LAUNCH_AGENTS.glob(f"{LABEL_PREFIX}*.plist"):
                lane_name = p.stem.replace(LABEL_PREFIX, "")
                subprocess.run(["launchctl", "unload", str(p)], capture_output=True)
                p.unlink()
                print(f"  ✓ {lane_name} removed")
            return 0
        print("Removing lane daemons...")
        for name in lanes:
            uninstall_lane(name)

    elif action == "status":
        return status()

    elif action == "restart":
        if not lanes:
            print("No lanes configured")
            return 0
        print("Restarting lane daemons...")
        for name in lanes:
            uninstall_lane(name)
        for name, lc in lanes.items():
            install_lane(name, lc)

    else:
        print(f"Unknown action: {action}", file=sys.stderr)
        print("Usage: install.py [install|uninstall|status|restart]", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
