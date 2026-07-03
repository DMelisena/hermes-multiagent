# ROADMAP — From Plugin to Core Feature ("Lanes")

The plugin (this folder) is phase 0. The end state is a lane-based bridge
upstreamed to hermes-agent, after which this plugin's bridge patch and
poller are DELETED and only router.yaml-style config remains.

## Target design: lane-based shared bridge

Core idea: the WhatsApp bridge becomes a standalone multi-consumer service.
Each Hermes profile runs its own FULL gateway process, attached to the
shared bridge on a named lane. No pollers, no CLI one-shots, no degraded
feature set — every lane gets streaming, slash commands, media, sessions,
identical to today's single-profile gateway.

```
                       ┌──────────────────────────────┐
WhatsApp ── Baileys ──>│ bridge.js (standalone svc)   │
                       │  lane router (sender -> lane)│
                       │  queues: default, io, work   │
                       └──┬───────────┬───────────┬───┘
       /messages?lane=default   ?lane=io     ?lane=work
                          │           │           │
                 gateway(default) gateway(io) gateway(work)
                 full features    full features full features
```

### Component changes (all in hermes-agent repo)

1. bridge.js (~80 lines)
   - `WHATSAPP_LANES` env: JSON `{ "io": {"senders": [...], "dm_only": true} }`
   - per-lane queue map; `_laneFor(event)` replaces the single push site
   - `GET /messages?lane=<name>` (default lane when param absent —
     backward compatible with every existing deployment)
   - `GET /lanes` introspection endpoint for health checks
   - optional `X-Lane-Token` shared secret per lane (defense: a misconfigured
     gateway must not drain another lane)

2. gateway/platforms/whatsapp.py (~40 lines)
   - config `whatsapp.lane: io` → append `?lane=io` to the poll URL
   - config `whatsapp.bridge_external: true` → adapter SKIPS spawning
     bridge.js and skips session/QR management; treats bridge as a
     remote service with health-check + retry
   - send path unchanged (`POST /send` is lane-agnostic; outbound goes
     through the one session regardless)

3. hermes_cli/gateway.py + subcommands (~60 lines)
   - `hermes whatsapp-bridge install|start|stop|status` — bridge as its
     own launchd/systemd unit, decoupled from any gateway lifecycle
   - today the default gateway owns the bridge process; that coupling is
     the reason `gateway stop` + `pkill bridge.js` is a two-step dance

4. config schema
   ```yaml
   # profile io's config.yaml
   whatsapp:
     bridge_external: true
     bridge_url: "http://127.0.0.1:3001"
     lane: io
   ```
   Lane->sender mapping lives with the BRIDGE service config (one source
   of truth), not per-profile (no split-brain on who owns a sender).

### Invariants the design must hold

- Exactly-once delivery per lane: lane assignment happens at enqueue time,
  before any drain. A sender is in at most one lane (validate at bridge
  startup; refuse to boot on overlap).
- Default-lane compatibility: absent `lane` param == today's behavior.
  Zero config change for existing single-profile users.
- One outbound identity: all lanes reply as the same WhatsApp number.
  This is inherent (one Baileys session) and must be documented as a
  feature constraint, not hidden.
- Session creds owned by the bridge service alone; gateways never touch
  `~/.hermes/whatsapp/session`.

### Risk register for the core patch

| Risk | Mitigation |
|---|---|
| Upstream rejects PR | Design is additive + backward compatible; default path untouched. If still rejected: maintain as a small fork of bridge.js only — same exposure as today's plugin. |
| Lane queue starvation (one lane's consumer dies, queue caps at MAX_QUEUE_SIZE) | Per-lane drop counters on /lanes; gateway health-check alarms. |
| Two gateways both claiming default lane | Bridge tracks consumer heartbeat per lane; log + 409 on double-claim. |
| Group messages: sender routed but group shared with default-lane users | `dm_only` per lane; group routing only on explicit `groups: [...]` allowlist. |
| Outbound rate: N gateways share one WhatsApp session | Bridge-side send queue with global rate limit (already partially exists). |

### Migration plan (plugin -> core)

1. PR merged, `hermes update` pulls lane-aware bridge.
2. Translate router.yaml lanes -> `WHATSAPP_LANES` bridge config.
3. `hermes whatsapp-bridge install && start` (standalone service).
4. Default profile config: `bridge_external: true` (keeps default lane).
5. `hermes -p io gateway install && start` with `lane: io`.
6. Unload io poller LaunchAgent; delete plugin's patcher + poller.
7. Plugin shrinks to docs + the lane config generator, or retires fully.

### Effort estimate

- bridge.js lanes + tests: 0.5 day
- whatsapp.py external-bridge mode: 0.5 day
- CLI bridge service commands: 0.5 day
- docs (user-guide page "One WhatsApp number, many agents"): 0.25 day
- PR review cycles: unknown, assume 1-2 weeks calendar

### Triggers to start phase 1 (any one suffices)

- A 2nd lane is requested (N>=2 routed profiles)
- A routed sender needs media in/out or slash commands
- The bridge patch anchors break twice in one month (upstream churn
  makes the plugin tax exceed the patch cost)
- Upstream expresses interest (issue/discussion filed first — file it
  BEFORE building, to test receptivity cheaply)

## Phase table

| Phase | What | Status |
|---|---|---|
| 0 | io hack: hardcoded Ghina routing, notes in warouter/ | DONE (blocked on WA re-link) |
| 0.5 | This plugin: router.yaml, generalized patcher/poller, installer | folder created; scripts to port |
| 1 | Upstream issue + lane-based bridge PR | not started |
| 2 | Migration, plugin retirement | after PR merge |
