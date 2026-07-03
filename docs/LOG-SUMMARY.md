# wa-multiagent — P0 log + status summary

Date: 2026-06-18 WIB
Profile: shiro
Plugin: `~/.hermes/profiles/shiro/plugins/wa-multiagent`

## Goal

Finish P0 for WhatsApp sender-based routing:

- keep one WhatsApp account
- route sender `6287751307448` to Hermes profile `io`
- keep default WhatsApp gateway for everyone else
- add guardrails so silent lane failures are visible

## Current result

Working / verified:

- WhatsApp gateway service starts.
- WhatsApp bridge connects.
- Bridge runs on configured port `3001`.
- `bridge.js` patch is applied on disk and loaded by running process.
- `/messages-io` route returns HTTP 200.
- Lane poller launchd unit is loaded and running.
- Andorina diag is green.
- Health cron exists and stays silent when checks pass.
- `alerts.py` blocks alert creation for lane-routed senders.

Still needs human smoke test:

- Send WhatsApp message from `6287751307448` to the linked WhatsApp number.
- Confirm poller routes it into `hermes -p io chat`.
- Confirm reply returns through same WhatsApp number.

## Final known-good commands

```bash
curl -s http://127.0.0.1:3001/health
curl -sI http://127.0.0.1:3001/messages-io
python3 ~/.hermes/profiles/shiro/skills/messaging/andorina/scripts/diag.py
launchctl list ai.hermes.wa-lane.io
python3 ~/.hermes/profiles/shiro/scripts/wa_lane_health.py
```

Expected:

- `/health` JSON has `"status":"connected"`.
- `/messages-io` returns HTTP 200.
- diag shows WhatsApp bridge online, connection connected, lane poller running.
- health script prints nothing and exits 0.

## What I tried

### 1. Start/restart default gateway

Ran:

```bash
hermes -p default gateway start
hermes -p default gateway status
```

Observed:

- gateway launchd service loaded
- WhatsApp adapter connected
- Discord failed due invalid token, unrelated
- API server emitted invalid API key warnings from local node client, unrelated

Conclusion:

- Default gateway was runnable.
- WhatsApp bridge could connect.

### 2. Checked whether QR re-link was still needed

Ran:

```bash
curl -s http://127.0.0.1:3000/health
pgrep -lf 'bridge.js'
```

Initial observation:

- old bridge process was running on port `3000`
- `/health` returned connected

Temporary wrong conclusion:

- thought port 3000 was authoritative
- thought previous 3001 docs were stale

Later correction:

- old bridge process was stale
- actual Hermes config says `bridge_port: 3001`
- after gateway restart, bridge spawned on `3001`

Final conclusion:

- QR re-link was not needed at time of check
- port `3001` is correct final port

### 3. Fixed diag and config port confusion

Files touched:

- `~/.hermes/profiles/shiro/skills/messaging/andorina/scripts/diag.py`
- `~/.hermes/skills/messaging/andorina/scripts/diag.py`
- `~/.hermes/profiles/shiro/skills/messaging/andorina/.env`
- `~/.hermes/profiles/shiro/plugins/wa-multiagent/router.yaml`
- `~/.hermes/profiles/shiro/scripts/wa_lane_health.py`

What happened:

- I briefly changed these to port 3000 after seeing old live process.
- Gateway restart proved configured bridge port is 3001.
- I reverted final state back to 3001.

Final correct state:

```text
BRIDGE_URL=http://127.0.0.1:3001
bridge_url: "http://127.0.0.1:3001"
```

### 4. Synced diag lane section into shiro profile copy

Problem:

- default Andorina `diag.py` had lane diagnostics
- shiro profile copy was older and did not show lane section

Fix:

```bash
cp ~/.hermes/skills/messaging/andorina/scripts/diag.py \
   ~/.hermes/profiles/shiro/skills/messaging/andorina/scripts/diag.py
```

Result:

- shiro diag now reports lane routing status
- detects missing bridge patch
- detects lane poller status

### 5. Re-applied bridge patch

Ran:

```bash
python3 ~/.hermes/profiles/shiro/plugins/wa-multiagent/scripts/apply_bridge_patch.py
```

Observed:

```text
Patch already current (hash: 9b76cd7129c0f9d2).
Syntax OK.
```

Verified:

```bash
grep -c "wa-multiagent lanes" ~/.hermes/hermes-agent/scripts/whatsapp-bridge/bridge.js
git -C ~/.hermes/hermes-agent status --porcelain scripts/whatsapp-bridge/bridge.js
```

Result:

- patch marker present
- `bridge.js` modified from git clean state

### 6. Installed lane poller

Ran:

```bash
cd ~/.hermes/profiles/shiro/plugins/wa-multiagent
python3 scripts/install.py install
python3 scripts/install.py status
launchctl list ai.hermes.wa-lane.io
```

Observed:

- lane daemon loaded
- label: `ai.hermes.wa-lane.io`
- running PID observed
- stdout/stderr log: `~/.hermes/logs/lane_io.log`

Note:

- plist path shown by installer was profile-local, but launchd unit was loaded and running. Operational state matters.

### 7. Restarted gateway/bridge to load patch

Ran:

```bash
hermes -p default gateway stop
pkill -f 'whatsapp-bridge/bridge.js'
hermes -p default gateway start
```

Observed after restart:

```bash
pgrep -lf 'bridge.js'
```

showed bridge running as:

```text
node .../bridge.js --port 3001 --session /Users/eliserver/.hermes/whatsapp/session --mode bot
```

Verified:

```bash
curl -s http://127.0.0.1:3001/health
curl -sI http://127.0.0.1:3001/messages-io
```

Result:

- `/health` connected
- `/messages-io` HTTP 200

### 8. Added health cron

Created script:

```text
~/.hermes/profiles/shiro/scripts/wa_lane_health.py
```

Cron:

```text
job_id: 17b2fd4c6482
name: wa-lane-health
schedule: 0 * * * *
mode: no_agent=True
```

Behavior:

- checks bridge patch marker
- checks bridge `/health`
- checks launchd unit `ai.hermes.wa-lane.io`
- prints alert text only on failure
- prints nothing on success

Verified:

```bash
python3 ~/.hermes/profiles/shiro/scripts/wa_lane_health.py
```

Final result:

- no output
- exit 0

Meaning:

- cron will stay silent when healthy
- cron will deliver alert text only when broken

### 9. Added `alerts.py` blind-spot guard

File:

```text
~/.hermes/profiles/shiro/skills/messaging/andorina/scripts/alerts.py
```

Behavior added:

- loads `wa-multiagent/router.yaml`
- normalizes sender IDs (`+`, spaces, `@suffix`, `:device` stripped)
- blocks `alerts.py add` when source is lane-routed

Reason:

- lane-routed senders bypass default queue
- `alerts.py` never sees those messages
- old behavior would create alert that silently never fires

Verified:

```bash
python3 alerts.py add 6287751307448 arya
python3 alerts.py add '+62 877 5130 7448' arya
python3 alerts.py add 6285555555555 arya
```

Result:

- routed sender blocked with `LANE_ROUTED_SENDER`
- formatted routed sender also blocked
- non-routed sender allowed
- test non-routed alert removed afterward

## Current logs to watch

Gateway:

```text
~/.hermes/logs/gateway.log
```

Lane poller:

```text
~/.hermes/logs/lane_io.log
```

Health cron script:

```text
~/.hermes/profiles/shiro/scripts/wa_lane_health.py
```

Plugin:

```text
~/.hermes/profiles/shiro/plugins/wa-multiagent
```

## Smoke test procedure

1. From phone/account `6287751307448`, send WhatsApp message to linked Hermes WhatsApp number.
2. Watch:

```bash
tail -f ~/.hermes/logs/lane_io.log
```

3. Expected:

- poller receives message from `/messages-io`
- poller invokes `hermes -p io chat`
- reply is sent back through bridge

4. Also watch default gateway:

```bash
tail -f ~/.hermes/logs/gateway.log
```

Expected:

- message from routed sender should not be handled by default profile

## Known pitfalls

### Stale bridge process can lie about port

Old process was running on 3000 while config said 3001. Restart resolved truth.

Rule:

- trust `~/.hermes/config.yaml` for desired port
- trust `pgrep -lf bridge.js` after restart for actual running port
- avoid drawing conclusions from stale bridge process

### Patch on disk is not patch in process

Applying patch changes `bridge.js`, but running Node process keeps old code until bridge restart.

Required after patch:

```bash
hermes -p default gateway stop
pkill -f 'whatsapp-bridge/bridge.js'
hermes -p default gateway start
```

### `curl /messages-io` can drain lane queue

Do not poll `/messages-io` for diagnostics except route existence checks with `HEAD`/`-I`.

Safer:

```bash
curl -sI http://127.0.0.1:3001/messages-io
```

### `alerts.py` / `inbox.py` blind spot

Default Andorina alert/inbox flows do not see lane-routed senders. Configure alerts inside lane profile instead, or remove sender from router.

## Final status

P0 infra is ready. Only remaining proof is human WhatsApp smoke test from `6287751307448`.

After smoke passes, this plugin is usable for current one-lane setup.

If a second lane is needed, begin roadmap Phase 1: proper upstream lane-based bridge instead of CLI poller path.
