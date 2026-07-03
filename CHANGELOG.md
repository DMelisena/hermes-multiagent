# wa-multiagent — Change Log

Date: 2026-06-21 (Asia/Jakarta, WIB)
Author: Shiro (planning) + delegated build subagent
Scope: Convert the wa-multiagent bridge-patch bundle into a real Hermes plugin,
       route all lane senders to the `io` profile, and fix WhatsApp @lid routing.

═══════════════════════════════════════════════════════════════════════════
SUMMARY
═══════════════════════════════════════════════════════════════════════════
The old wa-multiagent was an operational bundle: it patched bridge.js with
regex anchors (fragile, broke on every `hermes update`) and ran one launchd
poller per lane (only 1 of 8 lanes actually had a drainer — the other 7
silently dropped messages).

It is now a single Hermes plugin driven by the `pre_gateway_dispatch` hook.
One hook routes all lanes uniformly. No bridge.js patching. Survives updates.
Fails open (any router error → default gateway still handles the message).

Final state: 12 lanes, all → `io` profile. @lid privacy-ID senders resolve to
phone numbers via the bridge's lid-mapping session files. Deployed and live.

═══════════════════════════════════════════════════════════════════════════
1. PRELUDE — andorina-inbox plugin bug (separate plugin, fixed first)
═══════════════════════════════════════════════════════════════════════════
File: ~/.hermes/profiles/shiro/plugins/andorina-inbox/plugin.py
Bug:  `event.source.platform` is a Platform ENUM, not a string. The guard
      `if getattr(event.source, "platform", None) != "whatsapp"` was True for
      EVERY message → plugin recorded nothing (silent no-op).
Fix:  Compare against the enum's .value:
        platform = getattr(event.source, "platform", None)
        platform_value = getattr(platform, "value", platform)
        if platform_value != "whatsapp": return
Verified: enum→record, telegram→skip, string→record (backward compatible).

═══════════════════════════════════════════════════════════════════════════
2. PLUGIN BUILD — wa-multiagent bundle → Hermes plugin
═══════════════════════════════════════════════════════════════════════════
Dir: ~/.hermes/profiles/shiro/plugins/wa-multiagent/  (source)

Decision (load-bearing): the `pre_gateway_dispatch` hook can return
{action:skip} to OWN a message (gateway sends no reply). It CANNOT set a
profile — multiplex keys off source.profile at adapter ingress. So the plugin
subprocesses `hermes -p <profile>` itself (the proven io-poller path) instead
of trying to reroute via the gateway.

Files authored:
  plugin.yaml   — name: wa-multiagent, v1.0.0, kind: standalone,
                  provides_hooks: [pre_gateway_dispatch]
  __init__.py   — register(context) → register_hook("pre_gateway_dispatch",
                  router.pre_gateway_dispatch)
  router.py     — hook handler + lane lookup. Fail-open (any error → None).
                  Enum platform guard. mtime-cached lane map from router.yaml.
                  HIT → worker.enqueue + {action:skip}; MISS → None.
  worker.py     — background per-chat single-flight executor (ThreadPoolExecutor
                  + per-chat_id locks). enqueue() returns immediately (never
                  blocks the gateway thread). Job: runs
                  `hermes -p <profile> chat -q <prompt> -Q --continue
                  wa-<profile>-<chat>`, retries once without --continue on
                  "No session found matching", cleans reply, sends via andorina
                  send.py. Logs to ~/.hermes/logs/wa_multiagent.log.
  tests_router.py — unit tests.

Files deleted (obsolete bundle):
  scripts/apply_bridge_patch.py, scripts/apply_bridge_patch.sh,
  scripts/lane_poller.py, scripts/install.py, scripts/install.sh,
  scripts/test.py, scripts/TODO.txt, __pycache__/, .hermes/
  (router.yaml KEPT — it is the lane source of truth)

Unit tests (run twice — by subagent and re-verified by me): 4/4 PASS
  (a) whatsapp known sender → skip + enqueue
  (b) whatsapp unknown sender → None
  (c) telegram → None
  (d) broken event → None (fail-open, does not raise)

═══════════════════════════════════════════════════════════════════════════
3. CUTOVER — remove legacy machinery, deploy plugin
═══════════════════════════════════════════════════════════════════════════
- Copied plugin → ~/.hermes/plugins/wa-multiagent/  (DEFAULT profile, because
  the default gateway is the WhatsApp consumer: its config has
  platform: whatsapp; shiro's is empty {}).
- Enabled: `hermes -p default plugins enable wa-multiagent`
- Restored pristine bridge.js: `git checkout -- scripts/whatsapp-bridge/bridge.js`
  (removed 3 wa-multiagent patch markers; node --check OK)
- Removed legacy pollers:
    * ai.hermes.io-whatsapp-poller.plist (unloaded + deleted)
    * 9 launchctl labels ai.hermes.wa-lane.<lane> — plists were already
      deleted but jobs persisted in launchd's in-memory registry with
      KeepAlive, respawning on pkill. Fix: `launchctl remove` each label
      (NOT pkill). All 9 removed, no respawn.
- Restarted default gateway.

═══════════════════════════════════════════════════════════════════════════
4. LANE CONFIG — router.yaml
═══════════════════════════════════════════════════════════════════════════
- Grew from 8 → 12 lanes (added: hani, hana, selena, hendy).
- Fixed duplicate sender: 6289529186064 was on BOTH adiyat and hendy
  (dict last-write-wins → adiyat got no traffic). hendy reassigned to
  6282180637385; adiyat keeps 6289529186064.
- Repointed ALL 12 lanes → profile: io (the only existing profile among the
  targets; adiyat/elinna/ghina/... profiles do not exist on disk, so they
  errored at `hermes -p <name>`).
- Symlinked the live copy to the shiro source so edits never drift:
    ~/.hermes/plugins/wa-multiagent/router.yaml
      → ~/.hermes/profiles/shiro/plugins/wa-multiagent/router.yaml
  (router.py is NOT symlinked — it is copied on change.)

Final lanes (all profile: io):
  adiyat  6289529186064    elinna  6282299619191    ghina   6287751307448
  meisya  6283140818741    natasya 6282177100762    rayhan  6281225926565
  tika    6289673267671    vallen  6281226138292    hani    6281393278399
  hana    6281393278379    selena  6282234747191    hendy   6282180637385

═══════════════════════════════════════════════════════════════════════════
5. ALLOWLIST — bridge gate (~/.hermes/.env)
═══════════════════════════════════════════════════════════════════════════
Problem: bridge `--mode bot` drops any sender NOT in WHATSAPP_ALLOWED_USERS
BEFORE the gateway hook runs. It held ONE number (admin 6285173342248) — none
of the lanes → all lane messages dropped at the door.
Fix: WHATSAPP_ALLOWED_USERS now = admin + all 12 unique lane numbers (13 total),
derived from router.yaml so it can't drift. Gateway restarted to respawn the
bridge with the new env (verified in the live bridge process env, not just the
file).

═══════════════════════════════════════════════════════════════════════════
6. ROOT-CAUSE FIX — WhatsApp @lid privacy IDs (the "not responding" bug)
═══════════════════════════════════════════════════════════════════════════
Symptom: after all the above, still no replies to any lane number.

Trace: WhatsApp now addresses senders as @lid privacy IDs. The bridge adapter
(plugins/platforms/whatsapp/adapter.py:1094) passes the raw lid to the hook:
  event.source.user_id = "213425649143973@lid"
The router stripped it to "213425649143973" and looked THAT up in the lane map,
which keys on phone numbers (6282180637385) → never matched → every @lid message
fell through to the default gateway unanswered.

The bridge's allowlist.js already solved this via lid-mapping-*.json session
files. The router did not. That was the gap.

Fix (router.py):
  + import json
  + SESSION_DIR = ~/.hermes/whatsapp/session
  + _lid_aliases(bare, session_dir): walks lid-mapping-<id>.json and
    lid-mapping-<id>_reverse.json in both directions (mirrors the bridge's
    expandWhatsAppIdentifiers); returns all aliases; never raises.
  ~ Sender lookup now: try bare user_id, then its lid aliases, then chat_id,
    then its lid aliases — against the phone-number lane map.

Verified against REAL session files:
  213425649143973@lid (hendy via lid)   → io  (the failing case — now works)
  6282180637385@s.whatsapp.net (phone)  → io
  6287751307448@s.whatsapp.net (ghina)  → io
  999999999999@lid (unknown)            → None (falls through)

Synced router.py → live copy; gateway restarted (pid 71190).

═══════════════════════════════════════════════════════════════════════════
7. DEPLOYMENT STATE (verified)
═══════════════════════════════════════════════════════════════════════════
[✓] Live plugin files at ~/.hermes/plugins/wa-multiagent/
[✓] Live router.py contains the @lid fix (_lid_aliases present)
[✓] router.yaml symlink → shiro source, 12 lanes all → io
[✓] Plugin enabled (default profile)
[✓] Gateway running with patched code (pid 71190)
[✓] Bridge connected, queue draining, zero allowlist rejections since restart
[✓] Worker path proven: real WhatsApp reply delivered (send code=0 {"ok":true})
[✓] io profile responds

Pending only: observation of a real inbound lane message (none has arrived
since the last restart; the pipeline is idle and ready). On the next real
message, ~/.hermes/logs/wa_multiagent.log will show:
  job_start → (continue_missing → fresh) → send code=0 → job_done

═══════════════════════════════════════════════════════════════════════════
OPERATIONAL NOTES
═══════════════════════════════════════════════════════════════════════════
- Edit lanes: edit the SHIRO copy of router.yaml (symlink makes it live; the
  mtime cache auto-reloads — no gateway restart needed for lane edits).
- Edit router.py/worker.py: edit shiro source, then COPY to the live default
  copy (these are NOT symlinked), then restart the gateway.
- Add a lane NUMBER: update router.yaml AND WHATSAPP_ALLOWED_USERS in
  ~/.hermes/.env, then restart the gateway (bridge reloads allowlist on start).
- Stale docs: andorina SKILL.md (~lines 191-201) still describes the old
  bridge-patch + per-lane-poller design — now wrong, not yet updated.
