# wa-multiagent — operations guide

This plugin lets one WhatsApp linked-device session serve multiple Hermes profiles by routing selected senders into lane-specific pollers.

Current production lane:

```text
lane: io
profile: io
sender: 6287751307448
bridge: http://127.0.0.1:3001
poller launchd label: ai.hermes.wa-lane.io
poller log: ~/.hermes/logs/lane_io.log
```

## Mental model

```text
WhatsApp account
  -> bridge.js (Baileys, one linked-device session)
  -> route by sender from router.yaml
      default sender -> /messages        -> default Hermes gateway
      lane sender    -> /messages-<lane> -> lane_poller.py -> hermes -p <profile> chat
                                                       -> POST /send back to bridge
```

The bridge owns WhatsApp. The poller owns lane delivery. The target profile owns response generation.

## Daily health check

Run:

```bash
python3 ~/.hermes/profiles/shiro/skills/messaging/andorina/scripts/diag.py
```

Healthy output must include:

```text
✅ WhatsApp Bridge: Online
✅ WhatsApp Connection: connected
🛣️  Lane routing: 1 lane(s) configured: io
  ✅ Lane 'io': poller running (ai.hermes.wa-lane.io)
```

Also verify lane route exists:

```bash
curl -sI http://127.0.0.1:3001/messages-io | head -3
```

Expected:

```text
HTTP/1.1 200 OK
```

Use `-I` only. A normal GET can drain queued lane messages.

## Health cron

Cron job:

```text
job_id: 17b2fd4c6482
name: wa-lane-health
schedule: 0 * * * *
script: ~/.hermes/profiles/shiro/scripts/wa_lane_health.py
mode: no_agent=True
```

Behavior:

- success: prints nothing, no notification
- failure: prints alert text

Manual run:

```bash
python3 ~/.hermes/profiles/shiro/scripts/wa_lane_health.py
```

If output is empty and exit code is 0, lane infra is healthy.

## Start / restart

Gateway restart:

```bash
hermes -p default gateway stop
pkill -f 'whatsapp-bridge/bridge.js'
hermes -p default gateway start
```

Then wait 10-30 seconds and verify:

```bash
curl -s http://127.0.0.1:3001/health
python3 ~/.hermes/profiles/shiro/skills/messaging/andorina/scripts/diag.py
```

Expected `/health`:

```json
{"status":"connected", ...}
```

## Apply bridge patch

Run after every `hermes update`, or whenever `/messages-io` returns 404.

```bash
cd ~/.hermes/profiles/shiro/plugins/wa-multiagent
python3 scripts/apply_bridge_patch.py
```

Then restart gateway/bridge. Patch on disk does not affect already-running Node process.

Verify patch on disk:

```bash
grep -c "wa-multiagent lanes" ~/.hermes/hermes-agent/scripts/whatsapp-bridge/bridge.js
git -C ~/.hermes/hermes-agent status --porcelain scripts/whatsapp-bridge/bridge.js
```

Expected:

```text
1
 M scripts/whatsapp-bridge/bridge.js
```

## Install / restart lane poller

Install all lane pollers from `router.yaml`:

```bash
cd ~/.hermes/profiles/shiro/plugins/wa-multiagent
python3 scripts/install.py install
python3 scripts/install.py status
```

Check launchd directly:

```bash
launchctl list ai.hermes.wa-lane.io
```

Restart only lane poller:

```bash
cd ~/.hermes/profiles/shiro/plugins/wa-multiagent
python3 scripts/install.py install
```

The installer reloads the unit.

## Logs

Gateway:

```text
~/.hermes/logs/gateway.log
```

Lane poller:

```text
~/.hermes/logs/lane_io.log
```

Useful tails:

```bash
tail -f ~/.hermes/logs/gateway.log

tail -f ~/.hermes/logs/lane_io.log
```

Watch both during smoke test.

## Smoke test

Human step:

1. Send WhatsApp message from `6287751307448` to linked Hermes WhatsApp number.
2. Watch lane log:

```bash
tail -f ~/.hermes/logs/lane_io.log
```

Expected:

- lane poller receives message from `/messages-io`
- lane poller invokes `hermes -p io chat`
- bridge sends reply back via WhatsApp

Default gateway log should not show default-profile handling for that sender.

## Common failures

### `/messages-io` returns 404

Cause: bridge patch not loaded in running process.

Fix:

```bash
cd ~/.hermes/profiles/shiro/plugins/wa-multiagent
python3 scripts/apply_bridge_patch.py
hermes -p default gateway stop
pkill -f 'whatsapp-bridge/bridge.js'
hermes -p default gateway start
```

### diag says bridge offline

Check configured port:

```bash
grep -n 'bridge_port' ~/.hermes/config.yaml
pgrep -lf 'bridge.js'
```

Current correct port is `3001`. Stale bridge processes can keep old ports alive. Restart bridge before trusting port observations.

### poller not running

Fix:

```bash
cd ~/.hermes/profiles/shiro/plugins/wa-multiagent
python3 scripts/install.py install
launchctl list ai.hermes.wa-lane.io
```

### poller log shows connection refused

Bridge not up yet, wrong port, or gateway restarting.

Check:

```bash
curl -s http://127.0.0.1:3001/health
```

If connected now, poller should recover on next poll. If not, restart poller with installer.

### WhatsApp disconnected / QR needed

Check:

```bash
curl -s http://127.0.0.1:3001/health
```

If status is disconnected for more than 1 minute, watch gateway logs for QR:

```bash
hermes logs -f
```

Phone path:

```text
WhatsApp -> Settings -> Linked Devices -> Link Device -> scan QR
```

## Blind spots

`alerts.py` and `inbox.py` on default Andorina do not see lane-routed senders. Those messages are diverted before default queue.

Guard added:

```bash
python3 ~/.hermes/profiles/shiro/skills/messaging/andorina/scripts/alerts.py add 6287751307448 arya
```

Expected error:

```text
LANE_ROUTED_SENDER
```

If you need alerts for lane-routed sender, configure alert in the lane profile or remove sender from `router.yaml`.

## Safe edit sequence for router.yaml

1. Edit:

```text
~/.hermes/profiles/shiro/plugins/wa-multiagent/router.yaml
```

2. Re-apply bridge patch:

```bash
cd ~/.hermes/profiles/shiro/plugins/wa-multiagent
python3 scripts/apply_bridge_patch.py
```

3. Restart bridge:

```bash
hermes -p default gateway stop
pkill -f 'whatsapp-bridge/bridge.js'
hermes -p default gateway start
```

4. Reinstall pollers:

```bash
python3 scripts/install.py install
```

5. Verify:

```bash
python3 ~/.hermes/profiles/shiro/skills/messaging/andorina/scripts/diag.py
```

## Accepted limitations

Current plugin uses CLI one-shot lane poller path. Lane profiles do not get full gateway features:

- no slash commands
- no inbound media handling
- no streaming
- no platform-native conversation controls

This is acceptable for current one-lane use. If more lanes or richer WhatsApp features are needed, use `ROADMAP.md` Phase 1: upstream lane-based bridge.