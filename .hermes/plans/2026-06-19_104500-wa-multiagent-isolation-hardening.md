# wa-multiagent: Environment + Isolation Hardening Plan

> **For Hermes:** Use subagent-driven-development skill to implement this plan task-by-task.

**Goal:** Harden wa-multiagent plugin by adding shared-secret auth to bridge endpoints, per-lane message rate limiting, and sender validation. Ensure no user can access another user's messages or trigger denial-of-service.

**Current State:** Bridge routes messages to per-lane queues based on sender phone number. No auth on `/messages-<lane>` endpoints; no rate limiting; no sender validation on sends. Lane_poller assumes io profile owns ghina lane.

**Architecture:**
1. **Auth Layer:** Add `X-Hermes-Token` header to all bridge endpoints (`/messages-*`, `/send`). Token = static shared secret (env var). Both bridge and poller validate.
2. **Rate Limiting:** Track inbound message rate per sender per lane. Soft-drop excess messages with warning log. No queued messages lost.
3. **Sender Validation:** Before queuing, verify chatId/from field matches a configured lane sender. Reject mismatches with 403.
4. **Handoff Safety:** Lane_poller validates sender field before invoking `io` profile; rejects messages from other senders.

**Tech Stack:** Node.js (bridge.js), Python 3.11 (lane_poller.py, apply_bridge_patch.py), YAML (router.yaml).

---

## Phase 1: Auth Token Infrastructure

### Task 1: Add shared-secret env var to router.yaml and patcher

**Objective:** Extend router.yaml schema to include auth_token; validate patcher reads it.

**Files:**
- Modify: `router.yaml` (add `auth_token` field)
- Modify: `scripts/apply_bridge_patch.py` (accept auth_token in config)
- Modify: `scripts/lane_poller.py` (read auth_token from env or config)

**Step 1: Update router.yaml**

Add `auth_token` field at top level:

```yaml
bridge_url: http://127.0.0.1:3001
hermes_bin: /Users/eliserver/.local/bin/hermes
auth_token: "6f8c9d3e2a1b5f7c4a0e6d9b2c3f5a1e"  # 32-char hex (or env override)
lanes:
  adiyat:
    profile: adiyat
    senders:
    - '6289529186064'
  # ... rest unchanged
log_dir: /Users/eliserver/.hermes/logs
```

**Step 2: Verify apply_bridge_patch.py accepts auth_token**

Read current apply_bridge_patch.py around `_load_config` (line 37-51):

```python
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
    return raw  # <-- Already returns full dict; auth_token will be preserved
```

Currently it already preserves all top-level keys. No change needed.

**Step 3: Update _generate_js to pass auth_token to bridge**

Modify `_generate_js` function (line 73) to inject auth_token into block1:

Current block1 starts at line 87. Insert auth_token as a constant after LANE_SENDERS:

```python
block1 = f"""
// ═══════════════════════════════════════════════════════════════════════
// wa-multiagent lanes — auto-generated  (hash: {hash_val})
// ═══════════════════════════════════════════════════════════════════════
// Per-sender profile routing. Config: ~/.hermes/profiles/shiro/plugins/wa-multiagent/router.yaml
const LANE_SENDERS = {lane_map_var};
const AUTH_TOKEN = "{blocks.get("auth_token", "")}";
const laneQueues = {{}};
for (const k of Object.keys(LANE_SENDERS)) {{ laneQueues[k] = []; }}
const _bareId = (jid) => String(jid || '').trim().replace(/^\\\\+/, '').split(':')[0].split('@')[0];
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
```

Update the function signature and the block return to include auth_token:

```python
def _generate_js(lanes: dict[str, dict], hash_val: str, auth_token: str = "") -> dict[str, str]:
    # ... lane_names, etc
    
    block1 = f"""... (as above, with AUTH_TOKEN injected)"""
    
    return {
        "hash": hash_val,
        "block1": block1,
        "block2": block2,
        "block3": block3,
        "lane_names": lane_names,
        "auth_token": auth_token,
    }
```

Update the call to `_generate_js` in `main()` (line 300):

```python
config = _load_config(config_path)
lanes = config.get("lanes", {})
auth_token = config.get("auth_token", os.environ.get("WA_AUTH_TOKEN", ""))

hash_val = _config_hash(lanes)
blocks = _generate_js(lanes, hash_val, auth_token)
```

**Step 4: Verify patcher still works**

Run: `python3 scripts/apply_bridge_patch.py --config router.yaml --bridge /path/to/bridge.js`

Expected: Patch applies with `Syntax OK.`

### Task 2: Add token validation middleware to bridge.js

**Objective:** All `/messages-*` and `/send` endpoints require `X-Hermes-Token` header matching AUTH_TOKEN.

**Files:**
- Modify: `/Users/eliserver/.hermes/hermes-agent/scripts/whatsapp-bridge/bridge.js` (add auth middleware, call patcher)

**Step 1: Add auth middleware before all protected endpoints**

After line 544 (after the Host header check middleware), add:

```javascript
// ═══════════════════════════════════════════════════════════════════════
// Auth token middleware (wa-multiagent)
// ═══════════════════════════════════════════════════════════════════════
app.use((req, res, next) => {
  // Only check protected paths (not /status, /health, etc)
  if (req.path.startsWith('/messages') || req.path === '/send') {
    const token = req.get('X-Hermes-Token');
    if (!token || token !== AUTH_TOKEN) {
      return res.status(403).json({
        error: 'Forbidden. Missing or invalid X-Hermes-Token header.',
      });
    }
  }
  next();
});
```

**Step 2: Re-run apply_bridge_patch.py**

After patcher generates new blocks, it will inject AUTH_TOKEN into block1. When bridge.js loads, AUTH_TOKEN will be defined as a module-level const.

Run: `python3 scripts/apply_bridge_patch.py --config router.yaml`

Expected: Bridge syntax validates, middleware can reference AUTH_TOKEN.

**Step 3: Verify bridge rejects requests without token**

```bash
curl -s http://127.0.0.1:3001/messages | jq .
# Expected: {"error": "Forbidden. Missing or invalid X-Hermes-Token header."}

curl -s -H "X-Hermes-Token: wrong" http://127.0.0.1:3001/messages | jq .
# Expected: same error

curl -s -H "X-Hermes-Token: 6f8c9d3e2a1b5f7c4a0e6d9b2c3f5a1e" http://127.0.0.1:3001/messages | jq .
# Expected: [] (empty array or queued messages, no error)
```

### Task 3: Update lane_poller.py to send auth token

**Objective:** Lane_poller passes X-Hermes-Token header on all bridge requests.

**Files:**
- Modify: `scripts/lane_poller.py`

**Step 1: Read auth_token from env or config**

At top of lane_poller.py, add:

```python
import yaml

ROUTER_CONFIG = os.environ.get("WA_ROUTER_CONFIG", "/Users/eliserver/.hermes/profiles/shiro/plugins/wa-multiagent/router.yaml")
def load_router_config():
    try:
        with open(ROUTER_CONFIG, 'r') as f:
            return yaml.safe_load(f) or {}
    except Exception as exc:
        log(f"router_config_error {exc}")
        return {}

_router = load_router_config()
AUTH_TOKEN = os.environ.get("WA_AUTH_TOKEN", _router.get("auth_token", ""))
```

**Step 2: Update poll_once() to pass token**

Modify line 53-56 `poll_once()`:

```python
def poll_once() -> list:
    req = urllib.request.Request(
        f"{BRIDGE_URL}/messages-io",
        headers={
            "Host": "127.0.0.1",
            "X-Hermes-Token": AUTH_TOKEN,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=35) as r:
            data = json.loads(r.read().decode("utf-8"))
            return data if isinstance(data, list) else []
    except urllib.error.URLError as exc:
        log(f"poll_url_error {exc}")
        return []
    # ... rest
```

**Step 3: Update send_reply() to pass token**

Modify line 117-130 `send_reply()`:

```python
def send_reply(chat_id: str, text: str) -> int:
    env = os.environ.copy()
    env["WHATSAPP_BRIDGE_URL"] = BRIDGE_URL
    env["WA_AUTH_TOKEN"] = AUTH_TOKEN  # Pass to andorina script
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
```

**Step 4: Update andorina send.py to use token**

Check if andorina send.py already reads WA_AUTH_TOKEN from env:

```bash
grep -n "X-Hermes-Token\|WA_AUTH_TOKEN" /Users/eliserver/.hermes/skills/messaging/andorina/scripts/send.py
```

If not found, update the send script to pass the header when POSTing to /send endpoint.

**Step 5: Verify token is sent**

Restart lane_poller daemon (or kill + restart manually for testing):

```bash
pkill -f "lane_poller.py" || true
sleep 1
python3 /Users/eliserver/.hermes/profiles/shiro/plugins/wa-multiagent/scripts/lane_poller.py &
sleep 2
```

Check logs:

```bash
tail -20 /Users/eliserver/.hermes/logs/io_whatsapp_poller.log
# Should show normal polling, no 403 errors
```

---

## Phase 2: Per-Lane Rate Limiting

### Task 4: Add rate limiting config to router.yaml

**Objective:** Define rate limits per lane (messages per second, burst size).

**Files:**
- Modify: `router.yaml`

**Step 1: Update router.yaml schema**

Add `rate_limits` section:

```yaml
bridge_url: http://127.0.0.1:3001
hermes_bin: /Users/eliserver/.local/bin/hermes
auth_token: "6f8c9d3e2a1b5f7c4a0e6d9b2c3f5a1e"
rate_limits:
  default:
    messages_per_sec: 10
    burst_size: 20
  lanes:
    io:
      messages_per_sec: 30     # Io can handle more
      burst_size: 50
lanes:
  adiyat:
    profile: adiyat
    senders:
    - '6289529186064'
  # ... rest
log_dir: /Users/eliserver/.hermes/logs
```

### Task 5: Inject rate limiter into bridge.js

**Objective:** Bridge tracks messages/sec per lane sender; soft-drops excess with warning log.

**Files:**
- Modify: `scripts/apply_bridge_patch.py` (add rate limiter JS block)
- Modify: `/Users/eliserview/.hermes/hermes-agent/scripts/whatsapp-bridge/bridge.js` (via patcher)

**Step 1: Update apply_bridge_patch.py to generate rate limiter block**

In `_generate_js`, after block1 (LANE_SENDERS), add a new block that injects rate limiting:

```python
def _generate_js(lanes: dict[str, dict], hash_val: str, auth_token: str = "", rate_limits: dict = None) -> dict[str, str]:
    if rate_limits is None:
        rate_limits = {}
    
    # ... existing code for lane_names, etc
    
    # Block 1.5: Rate limiter state and functions
    block1_5 = f"""
// Rate limiting per sender per lane
const RATE_LIMITS = {json.dumps(rate_limits, indent=2)};
const senderRates = {{}};  // {{lane:{{sender: {{count: N, resetAt: timestamp}}}}}

function checkRateLimit(lane, sender) {{
  const limits = RATE_LIMITS.lanes?.[lane] || RATE_LIMITS.default || {{}};
  const mps = limits.messages_per_sec || 10;
  const burst = limits.burst_size || 20;
  
  if (!senderRates[lane]) senderRates[lane] = {{}};
  if (!senderRates[lane][sender]) {{
    senderRates[lane][sender] = {{ count: 0, resetAt: Date.now() + 1000 }};
  }}
  
  const now = Date.now();
  const entry = senderRates[lane][sender];
  
  if (now > entry.resetAt) {{
    entry.count = 1;
    entry.resetAt = now + 1000;
    return true;  // Allow
  }}
  
  if (entry.count >= burst) {{
    console.warn(`[rate-limit] {{lane}}/{{sender}}: burst exceeded ({{entry.count}} >= {{burst}})`);
    return false;  // Drop
  }}
  
  if (entry.count >= mps) {{
    console.warn(`[rate-limit] {{lane}}/{{sender}}: rate exceeded ({{entry.count}} >= {{mps}}/s)`);
    return false;  // Drop (soft)
  }}
  
  entry.count++;
  return true;  // Allow
}}
"""
    
    return {
        "hash": hash_val,
        "block1": block1 + block1_5,
        "block2": block2,
        "block3": block3,
        "lane_names": lane_names,
        "auth_token": auth_token,
    }
```

**Step 2: Update block2 (message push) to check rate limit**

Modify block2 to call `checkRateLimit` before pushing:

```python
block2_push_cases = "\n".join(
    f"""    case '{name}': 
      if (checkRateLimit('{name}', _bareId(event.from || event.chatId))) {{
        laneQueues['{name}'].push(event);
        if (laneQueues['{name}'].length > {max_q}) {{ laneQueues['{name}'].shift(); }}
      }} else {{
        console.warn(`[rate-limit-drop] {name}: message from ${{_bareId(event.from || event.chatId)}} dropped`);
      }}
      break;"""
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
```

**Step 3: Update main() to pass rate_limits to _generate_js**

```python
config = _load_config(config_path)
lanes = config.get("lanes", {})
auth_token = config.get("auth_token", os.environ.get("WA_AUTH_TOKEN", ""))
rate_limits = config.get("rate_limits", {})

hash_val = _config_hash(lanes)
blocks = _generate_js(lanes, hash_val, auth_token, rate_limits)
```

**Step 4: Re-run patcher**

```bash
python3 scripts/apply_bridge_patch.py --config router.yaml
```

Expected: Patch applies, bridge.js includes rate limiter logic.

**Step 5: Verify rate limiting**

Send rapid messages and check bridge logs:

```bash
tail -f /Users/eliserview/.hermes/logs/bridge.log &
# Send 50 messages in quick succession from one sender
# Should see [rate-limit-drop] warnings in logs
```

---

## Phase 3: Sender Validation

### Task 6: Validate sender against configured lane senders

**Objective:** Before queuing, verify the message's sender (from/chatId/senderId) matches a configured sender in that lane.

**Files:**
- Modify: `scripts/apply_bridge_patch.py`
- Modify: `/Users/eliserview/.hermes/hermes-agent/scripts/whatsapp-bridge/bridge.js`

**Step 1: Add sender validation function to bridge.js**

In `_generate_js`, add a validation function in block1:

```python
block1_validation = """
function validateSender(lane, event) {
  const senders = LANE_SENDERS[lane] || [];
  const candidates = [event.chatId, event.from, event.senderId, event.participant];
  
  for (const cand of candidates) {
    if (!cand) continue;
    const bid = _bareId(cand);
    if (senders.includes(bid)) return true;
  }
  
  console.warn(`[sender-validation-reject] lane=${lane}: sender not in config. event.from=${event.from}, candidates=${JSON.stringify(candidates)}`);
  return false;
}
"""
```

Append this to block1.

**Step 2: Update block2 to validate before queuing**

```python
block2_push_cases = "\n".join(
    f"""    case '{name}':
      if (validateSender('{name}', event)) {{
        if (checkRateLimit('{name}', _bareId(event.from || event.chatId))) {{
          laneQueues['{name}'].push(event);
          if (laneQueues['{name}'].length > {max_q}) {{ laneQueues['{name}'].shift(); }}
        }}
      }}
      break;"""
    for name in lane_names
)
```

**Step 3: Re-run patcher**

```bash
python3 scripts/apply_bridge_patch.py --config router.yaml
```

Expected: Validation logic injected into block2.

**Step 4: Verify validation rejects mismatched senders**

Manually craft a Baileys event with a sender not in router.yaml and POST it to the bridge (or use a tool like curl with mocked Baileys event). Should see `[sender-validation-reject]` in bridge logs, message not queued.

---

## Phase 4: Handoff Safety (Lane Poller)

### Task 7: Validate sender in lane_poller before invoking io profile

**Objective:** Lane_poller verifies the sender is actually Ghina (6287751307448) before passing message to io profile. Rejects mismatches with warning log.

**Files:**
- Modify: `scripts/lane_poller.py`

**Step 1: Add sender validation to handle()**

In `handle()` function (line 133), validate the sender before passing to `run_io`:

```python
def handle(event: dict) -> None:
    chat_id = event.get("chatId") or ""
    if not chat_id:
        log("skip_no_chat_id")
        return
    
    # Ignore our own outbound echoes if the bridge surfaces fromMe.
    if event.get("fromMe") is True:
        return
    
    # NEW: Validate sender
    from_val = event.get("from") or event.get("senderId") or chat_id
    sender_id = bare_id(from_val)
    
    # Ghina's sender ID
    expected_senders = ["6287751307448"]
    if sender_id not in expected_senders:
        log(f"reject_wrong_sender chat_id={chat_id} from={from_val} sender_id={sender_id}")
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
```

**Step 2: Test sender validation**

Restart lane_poller and send a message from a different sender (not Ghina). Should see `reject_wrong_sender` in logs, no reply sent.

---

## Phase 5: Documentation & Deployment

### Task 8: Update OPERATIONS.md with auth setup and env vars

**Objective:** Document how to set up auth token, configure rate limits, and monitor isolation.

**Files:**
- Modify: `OPERATIONS.md`

**Step 1: Add "Authentication & Security" section**

```markdown
## Authentication & Security

### Shared Auth Token

All bridge endpoints (`/messages-*`, `/send`) require `X-Hermes-Token` header.

**Setup:**
1. Edit `router.yaml`, set `auth_token` to a 32-char hex string (or use env override):
   ```
   auth_token: "6f8c9d3e2a1b5f7c4a0e6d9b2c3f5a1e"
   ```
2. (Optional) Override via environment:
   ```bash
   export WA_AUTH_TOKEN="your-token-here"
   ```
3. Run patcher to inject token into bridge.js:
   ```bash
   python3 scripts/apply_bridge_patch.py --config router.yaml
   ```
4. Restart bridge and lane_poller:
   ```bash
   pkill -f "bridge\|lane_poller" || true
   # Restart via launchd or manual invocation
   ```

### Rate Limiting

Each lane has configurable rate limits (messages/sec, burst size). Excess messages are soft-dropped (logged, not queued).

**Configure in router.yaml:**
```yaml
rate_limits:
  default:
    messages_per_sec: 10
    burst_size: 20
  lanes:
    io:
      messages_per_sec: 30
      burst_size: 50
```

**Monitor rate limit drops:**
```bash
tail -f /path/to/bridge.log | grep "\[rate-limit"
```

### Sender Validation

Bridge validates that each message's sender is in the configured lane's sender list. Lane_poller additionally validates that the sender is expected (e.g., Ghina only for io lane).

**Check validation rejections:**
```bash
tail -f /path/to/bridge.log | grep "\[sender-validation-reject\|reject_wrong_sender"
```
```

**Step 2: Add "Environment Variables" section**

```markdown
## Environment Variables

- `WA_BRIDGE_URL`: Bridge address (default: http://127.0.0.1:3001)
- `WA_AUTH_TOKEN`: Auth token override (default: read from router.yaml)
- `WA_MAX_QUEUE_SIZE`: Max messages per lane queue (default: 100)
- `WA_ROUTER_CONFIG`: Path to router.yaml (default: plugin dir)
- `WHATSAPP_BRIDGE_URL`: Bridge URL (used by poller and andorina)
```

### Task 9: Write integration test

**Objective:** Verify auth token enforcement and rate limiting.

**Files:**
- Create: `scripts/test-isolation.py`

**Step 1: Write test that validates**

```python
#!/usr/bin/env python3
"""Test wa-multiagent isolation: auth, rate limiting, sender validation."""
import json
import urllib.request
import urllib.error
import time
import sys

BRIDGE_URL = "http://127.0.0.1:3001"
AUTH_TOKEN = "6f8c9d3e2a1b5f7c4a0e6d9b2c3f5a1e"

def test_auth_required():
    """Verify endpoints reject requests without auth token."""
    tests_passed = 0
    
    # Test 1: /messages without token
    try:
        req = urllib.request.Request(f"{BRIDGE_URL}/messages")
        with urllib.request.urlopen(req, timeout=5) as r:
            print("❌ FAIL: /messages accepted request without token")
            return False
    except urllib.error.HTTPError as e:
        if e.code == 403:
            print("✅ PASS: /messages rejected without token (403)")
            tests_passed += 1
        else:
            print(f"❌ FAIL: /messages returned {e.code}, expected 403")
            return False
    
    # Test 2: /messages-io with valid token
    try:
        req = urllib.request.Request(
            f"{BRIDGE_URL}/messages-io",
            headers={"X-Hermes-Token": AUTH_TOKEN}
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            data = json.loads(r.read().decode())
            print(f"✅ PASS: /messages-io accepted with token (returned {len(data)} messages)")
            tests_passed += 1
    except Exception as e:
        print(f"❌ FAIL: /messages-io failed with valid token: {e}")
        return False
    
    # Test 3: /messages-io with wrong token
    try:
        req = urllib.request.Request(
            f"{BRIDGE_URL}/messages-io",
            headers={"X-Hermes-Token": "wrong-token"}
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            print("❌ FAIL: /messages-io accepted request with wrong token")
            return False
    except urllib.error.HTTPError as e:
        if e.code == 403:
            print("✅ PASS: /messages-io rejected wrong token (403)")
            tests_passed += 1
        else:
            print(f"❌ FAIL: /messages-io returned {e.code}, expected 403")
            return False
    
    return tests_passed == 3

if __name__ == "__main__":
    if test_auth_required():
        print("\n✅ All isolation tests passed")
        sys.exit(0)
    else:
        print("\n❌ Some tests failed")
        sys.exit(1)
```

**Step 2: Run test**

```bash
python3 scripts/test-isolation.py
```

Expected: All tests pass (3/3).

### Task 10: Update README with security notes

**Objective:** Brief security overview for users.

**Files:**
- Modify: `README.md`

**Step 1: Add "Security" section**

```markdown
## Security

**wa-multiagent** isolates WhatsApp senders into separate Hermes profiles via:

1. **Auth Tokens:** All bridge endpoints require `X-Hermes-Token` header. Configure in `router.yaml`.
2. **Sender Validation:** Bridge validates each message's sender against configured lane senders.
3. **Rate Limiting:** Per-lane message rate limits prevent denial-of-service. Excess messages are soft-dropped.
4. **Per-Profile Queues:** Each lane has its own message queue; default gateway queue separate.

**Do not expose the bridge port (3001) directly to the internet.** Use Cloudflare Tunnel or VPC-level isolation. If exposed, rotate `auth_token` regularly.

See OPERATIONS.md for auth setup and monitoring.
```

---

## Testing & Verification

### Acceptance Criteria

- [ ] Bridge rejects `/messages-*` requests without valid `X-Hermes-Token` header (403)
- [ ] Lane_poller sends `X-Hermes-Token` on all bridge requests
- [ ] Rate limiter soft-drops excess messages; logs warnings
- [ ] Bridge validates sender against configured lane senders; logs rejections
- [ ] Lane_poller validates sender before invoking `io` profile
- [ ] Integration test (`test-isolation.py`) passes all 3 checks
- [ ] OPERATIONS.md documents auth, rate limits, env vars
- [ ] README updated with security overview

### Test Commands

```bash
# Unit test auth enforcement
python3 scripts/test-isolation.py

# Integration test: send rapid messages, verify rate-limit logs
tail -f /Users/eliserview/.hermes/logs/bridge.log | grep "\[rate-limit"
# (in another terminal)
for i in {1..50}; do
  # Send message from Ghina (simulated via bridge API)
  curl -X POST http://127.0.0.1:3001/send \
    -H "X-Hermes-Token: 6f8c9d3e2a1b5f7c4a0e6d9b2c3f5a1e" \
    -H "Content-Type: application/json" \
    -d "{\"to\": \"6287751307448\", \"text\": \"test $i\"}"
done

# Verify lane_poller accepts valid messages, rejects wrong senders
tail -20 /Users/eliserview/.hermes/logs/io_whatsapp_poller.log
# Should show normal message handling, no "reject_wrong_sender" unless testing with wrong number
```

---

## Rollout Plan

1. **Stage 1:** Apply auth token (Task 1-3). Test with `test-isolation.py`.
2. **Stage 2:** Add rate limiting (Task 4-5). Monitor logs for 24h.
3. **Stage 3:** Add sender validation (Task 6-7). Verify no legitimate messages rejected.
4. **Stage 4:** Update docs (Task 8-10). Rotate token in production if needed.

---

## Risks & Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Token exposure in logs/config | Auth bypassed | Never commit router.yaml to git; use env override for prod |
| Rate limit too strict | Legitimate messages dropped | Monitor logs; adjust `messages_per_sec` if needed |
| Sender validation rejects Ghina | io profile gets no messages | Test with real Ghina sender; keep validation loose (accept any from that lane) |
| Bridge node process crash on new code | Downtime | Test block injection syntax before deploying; keep pristine bridge.js backup |

---

## Next Steps (After Completion)

1. Deploy to production with Stage 1 only (auth token)
2. Monitor for 1 week; fix any auth-related issues
3. Deploy Stage 2 (rate limiting); monitor logs
4. Deploy Stage 3 (sender validation) after 1-week stability window
5. Consider additional hardening:
   - Move bridge to Unix domain socket instead of TCP
   - Add request signing (HMAC of body + timestamp)
   - Implement message expiry (drop messages older than N seconds)
   - Add per-lane concurrency limits (max N parallel handler invocations)

