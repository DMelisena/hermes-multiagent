# Why a Plugin, Not a Core Patch

The question is not "plugin or patch" in the abstract. It is: where does the
routing decision live, who owns the blast radius when it breaks, and what
survives `hermes update`. Read the board.

## 1. The structural reason: Hermes core has no seam here

A patch is only the right move when the codebase offers a seam — a stable
extension point you can hook without rewriting the host. For inbound
WhatsApp routing, Hermes has none:

- **Hooks are agent-lifecycle, not message-lifecycle.** Hermes shell/gateway
  hooks fire on `pre_tool_call`, `post_tool_call`, `pre_llm_call`,
  `on_session_start`, `on_session_finalize`. There is no `message_received`
  event. A plugin (or patch) that waits for "inbound WhatsApp message" as a
  hook will never run. Verified 2026-06-11; documented in
  `~/.hermes/scripts/warouter/IO_WHATSAPP_ROUTER_NOTES.md`.
- **The bridge queue is destructive.** `GET /messages` does
  `messageQueue.splice(0, length)` — first consumer wins, message gone.
  Two consumers race; messages are lost nondeterministically. Any design
  with a second reader on the SAME queue is broken by construction. The
  split must happen INSIDE bridge.js, before the drain.
- **Profile resolution is process-scoped.** `set_hermes_home_override`
  exists, but the cron scheduler — the one core consumer — deliberately
  serializes profile-pinned jobs because the override leaks across
  concurrent tasks in one process. The gateway is maximally concurrent.
  An in-process "answer this sender as profile io" patch would either
  serialize the whole gateway (unacceptable) or risk cross-profile
  contamination: io's memory writes landing in default's MEMORY.md,
  default's audio cache receiving io's TTS, skills resolution flapping
  mid-turn. Process isolation is the ONLY contamination guarantee Hermes
  offers today. The plugin keeps it: each lane is a separate
  `hermes -p <profile>` process.

No seam means a core patch is not a patch — it is a fork of the gateway
runner and the agent cache. Different magnitude, different owner.

## 2. The maintenance reason: who pays on every update

A core patch to `gateway/run.py` + `gateway/platforms/whatsapp.py` +
`bridge.js` touches three of the most actively edited files in the repo
(`run.py` is 8000+ lines and moves constantly). Every `hermes update`
becomes a manual merge. Conflict resolution on a hot file you do not own
is a recurring tax with no upper bound.

The plugin's exposure is one file: `bridge.js`, ~60 inserted lines, three
anchors. The patcher (`scripts/apply_bridge_patch.sh`) is idempotent and
fails loud on anchor drift — exit codes 2/3/4 name the missing anchor.
Worst case after an update: one script run + one bridge restart. The tax
is bounded, visible, and automatable (post-update hook later).

Everything else the plugin does lives OUTSIDE the repo: router.yaml,
poller, launchd units. Updates cannot touch them.

## 3. The blast-radius reason: failure isolation

- Plugin poller crashes → routed senders go quiet; default gateway, all
  other platforms, all other senders unaffected. launchd restarts it.
- A core-patched gateway crashes → EVERYTHING goes down: Telegram, cron
  delivery, every WhatsApp sender, kanban watchers.

Routing for one ADHD-support contact must never be load-bearing for the
whole gateway. A plugin makes that boundary physical (separate PID),
not just logical.

## 4. The reversibility reason

Plugin removal: unload launchd unit, re-run `hermes update` (restores
pristine bridge.js), delete folder. Zero residue in core.

Core patch removal: revert commits across three files that have since
moved underneath you. Expensive-to-reverse changes need stronger
justification than "one sender routes to one profile." This does not
clear that bar — yet. (See ROADMAP.md for when it does.)

## 5. The scope-honesty reason

Current need: 1 routed sender, 1 extra profile, text-mostly traffic,
degraded feature set acceptable (no streaming/slash/media-in). That is a
plugin-sized problem. Building the full per-sender multi-tenancy into core
for it is solving a future problem with present complexity — and the
future version (lanes, below) has a BETTER shape than what we would patch
in today. Patching now would bake the poller's weaknesses (one-shot CLI
path, prompt-wrapped persona, no media) into core API surface we would
then have to deprecate.

## 6. What the plugin model costs (named, not hidden)

- Routed lanes run `hermes chat -q`: no streaming, no slash commands, no
  inbound media, reply-extraction by stdout scraping (fragile to CLI
  output format changes — `clean_reply()` strips warnings/session lines).
- bridge.js patch is still a patch — just minimal and self-healing.
- Per-message process spawn: ~1-3s CLI startup overhead per reply.
- Two sources of truth for WhatsApp auth (gateway env + lane config).

These costs are acceptable at N=1 lane. They stop being acceptable around
N=3 lanes or first media-heavy lane. That threshold is the trigger for
the core patch. ROADMAP.md defines it.

## Verdict

Plugin because: no core seam exists, the patch surface is hot files we do
not own, failure must stay isolated, the change must be reversible, and
the current need is one lane. Core patch later because: the lane design
is genuinely general, removes the degraded-features cost, and deletes
this plugin's bridge patch entirely. The plugin is scaffolding. The
building is in ROADMAP.md.
