# NEXT STEPS — wa-multiagent (operator action list)

What YOU do after, ordered. P0 = blocks live use. P1 = makes it real. P2 = future.
ROADMAP.md covers the plugin->core upstream path; THIS file is the operator's
to-do, not the architecture.

═══════════════════════════════════════════════════════════════════
P0 — UNBLOCK LIVE USE (nothing routes until these done)
═══════════════════════════════════════════════════════════════════

[ ] 1. RE-LINK WHATSAPP SESSION  (hard blocker — feature untestable end-to-end)
       WhatsApp inbound dead: stale linked-device session.
       - Start bridge, scan QR:
           hermes -p default gateway start
           # watch logs for QR: hermes logs -f
       - Confirm linked: phone -> Linked Devices shows the session.
       - Until done: lane routing CANNOT be tested with a real message.

[ ] 2. FIX diag.py BRIDGE PORT BUG  (pre-existing Andorina bug, 1 line)
       diag.py probes localhost:3000; bridge runs on 3001.
       File: ~/.hermes/skills/messaging/andorina/scripts/diag.py
       Change check URL 3000 -> 3001. Also prefer 127.0.0.1 over localhost
       (macOS resolves localhost to ::1 first).

[ ] 3. RESTART BRIDGE TO LOAD PATCH  (patch on disk != patch running)
       Bridge.js is PATCHED on disk but the running process predates it.
           hermes -p default gateway stop
           pkill -f 'whatsapp-bridge/bridge.js'
           hermes -p default gateway start
       Verify route live:
           curl -s 127.0.0.1:3001/messages-io   # must NOT 404

[ ] 4. INSTALL + START THE LANE POLLER  (no poller = lane drains nowhere)
           cd ~/.hermes/profiles/shiro/plugins/wa-multiagent
           python3 scripts/install.py install
           python3 scripts/install.py status   # ai.hermes.wa-lane.io running?
       Then diag confirms:
           python3 ~/.hermes/skills/messaging/andorina/scripts/diag.py
           # lane section: bridge PATCHED + poller running, both green

[ ] 5. END-TO-END SMOKE TEST  (the actual proof)
       From sender 6287751307448, message the WA number.
       Expect: routed to `hermes -p io chat`, reply sent back via same number.
       Check poller log for the turn. If it lands in DEFAULT profile instead,
       lane match failed -> recheck router.yaml senders + bridge marker.

═══════════════════════════════════════════════════════════════════
P1 — MAKE IT ROBUST (after it works once)
═══════════════════════════════════════════════════════════════════

[ ] 6. FINISH THE INFOGRAPHIC  (Step 6 blocked, pick one)
       Prompt ready: .../baoyu-infographic/infographic/wa-multiagent/prompts/infographic.md
       (a) Enable image toolset for shiro so image_generate loads, then I rerun.
       (b) Paste prompt into external DALL-E/Midjourney/FAL, drop PNG in that dir.
       (c) ComfyUI (4-12GB download, GPU check) — only if a/b refused.

[ ] 7. POST-`hermes update` DRILL  (the #1 way this breaks)
       After every `hermes update`, bridge patch dies. Recovery:
           cd ~/.hermes/profiles/shiro/plugins/wa-multiagent
           python3 scripts/apply_bridge_patch.py   # re-apply, fails loud on drift
           # then restart bridge (step 3)
       NOTE: bridge_health.py now auto-repatches before its restarts — but
       a manual `hermes update` outside that path still needs this. Consider
       a post-update hook or cron that runs the patcher + diag.

[ ] 8. ADD A HEALTH CRON  (catch silent lane death)
       Lane poller can die quietly (launchd KeepAlive helps but not guaranteed).
       Cron: run diag.py lane section hourly; alert if marker missing OR
       poller not in launchctl list. Lane-routed senders fall back to default
       profile silently otherwise — you won't notice until someone complains.

[ ] 9. DOCUMENT THE BLIND SPOT FOR USERS  (already in SKILL.md, enforce it)
       alerts.py / inbox.py NEVER see lane-routed senders. If you set an alert
       on 6287751307448, it will never fire. SKILL.md warns; make sure any
       alert-setup flow checks router.yaml senders first.

═══════════════════════════════════════════════════════════════════
P2 — SCALE / UPSTREAM (only when triggered)
═══════════════════════════════════════════════════════════════════

[ ] 10. SECOND LANE = START PHASE 1
        The moment you want a 2nd routed profile (N>=2), the CLI one-shot
        path's limits (no streaming/media/slash) start hurting. That is the
        trigger to begin ROADMAP.md phase 1 (lane-based core bridge).

[ ] 11. FILE UPSTREAM ISSUE BEFORE BUILDING  (cheap receptivity test)
        ROADMAP.md phase 1 says: file a hermes-agent issue/discussion describing
        the lane-based bridge FIRST. Test if maintainers want it before spending
        the ~1.75 days of build. If yes -> PR. If no -> stay on plugin/fork.

[ ] 12. PHASE 2 MIGRATION  (after PR merges)
        Translate router.yaml -> WHATSAPP_LANES, install standalone bridge svc,
        flip default profile to bridge_external, delete patcher + poller.
        Plugin shrinks to docs + config generator. See ROADMAP.md migration plan.

═══════════════════════════════════════════════════════════════════
QUICK REFERENCE
═══════════════════════════════════════════════════════════════════
Plugin dir   ~/.hermes/profiles/shiro/plugins/wa-multiagent
Bridge       ~/.hermes/hermes-agent/scripts/whatsapp-bridge/bridge.js (port 3001)
Lane config  plugin/router.yaml  (lane 'io' -> profile 'io', sender 6287751307448)
Patcher      plugin/scripts/apply_bridge_patch.py  (idempotent, fails loud on drift)
Poller       ~/.hermes/skills/messaging/andorina/scripts/lane_poller.py
Launchd      ai.hermes.wa-lane.<lane>
CI           plugin/scripts/test.py  (9/9 pass)
Diag         andorina/scripts/diag.py  (has lane health section)
Infographic  plugin baoyu .../infographic/wa-multiagent/prompts/infographic.md

CRITICAL PATH: do P0 1->2->3->4->5 in order. Each unblocks the next.
Nothing routes a real message until all five are green.
