# wa-multiagent

One WhatsApp number. Many Hermes agents. Routed by sender.

```
WhatsApp inbound
   -> bridge.js (one Baileys session, port 3001)
   -> lane match? (router.yaml: sender -> lane)
        no  -> /messages        -> default gateway      -> default profile
        yes -> /messages-<lane> -> lane poller (launchd) -> hermes -p <profile> chat
                                                          -> POST /send (same bridge)
```

Contents:

```
plugin.yaml      manifest (operational plugin, no LLM tools)
router.yaml      lane config: sender -> profile, persona, timeouts
README.md        this file
WHY-PLUGIN.md    why this is a plugin, not a core patch (read it)
WHY-ANDORINA.md  why Andorina-integrated, not standalone (the split: hands vs heartbeat)
ROADMAP.md       the future core patch: lane-based bridge, upstream PR plan
LOG-SUMMARY.md   P0 execution log: tried/worked/failed/current smoke-test status
OPERATIONS.md    detailed runbook: health checks, restart, patch, poller, smoke test
scripts/
  apply_bridge_patch.sh   idempotent bridge.js patcher (re-run after hermes update)
  lane_poller.py          per-lane poller daemon (parameterized by LANE env)
  install.sh              generates + loads launchd units per lane   [TODO]
```

Operational notes:

- Bridge patch dies with `hermes update`. Re-run `scripts/apply_bridge_patch.sh`
  after every update. It fails LOUD if bridge.js anchors drifted — never
  silently skips. Then restart bridge:
  `hermes -p default gateway stop; pkill -f 'whatsapp-bridge/bridge.js'; hermes -p default gateway start`
- Bridge URL must be `127.0.0.1`, not `localhost` (macOS resolves localhost
  to ::1 first; other services may squat IPv6 :3001).
- Routed lanes use the CLI one-shot path (`hermes -p X chat -q ... --continue`).
  They do NOT get gateway features: no streaming, no slash commands, no
  inbound media, no draft edits. That is the accepted cost. See ROADMAP.md
  for the path that removes it.
- Predicate matches `participant` too: a routed sender's GROUP messages also
  route unless `dm_only: true` for the lane.

Origin: ~/.hermes/scripts/warouter (io/Ghina hack, 2026-06-11), generalized.
