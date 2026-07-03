# Why Andorina-Integrated, Not Standalone

WHY-PLUGIN.md answered "plugin vs core patch." This answers a different
question: given that a plugin exists, where does its surface area STOP and
where does the Andorina skill START. The answer is a split, not a merger
and not a clean separation. Read the seam.

The feature is one capability — "route WhatsApp senders to different Hermes
profiles" — implemented across two homes:

- **Andorina skill** (`~/.hermes/skills/messaging/andorina`) owns everything
  an agent touches: sending, contact resolution, inbox reads, diagnostics,
  bridge health, AND the lane poller itself.
- **wa-multiagent plugin** (this folder) owns only what runs with no agent
  present: the bridge.js patcher, the launchd installer, `router.yaml`, CI.

The poller daemon (`lane_poller.py`) does not live here. It lives in
Andorina's `scripts/` directory and replies through Andorina's `send.py`.
That placement is the thesis in physical form.

```
agent-facing (Andorina skill)        unattended infra (this plugin)
─────────────────────────────        ──────────────────────────────
send.py        contacts.py           apply_bridge_patch.sh
inbox.py       alerts.py             install.sh   (launchd units)
diag.py        bridge_health.py      router.yaml  (lane config)
lane_poller.py  ← runs as daemon     plugin.yaml  (manifest)
                  but owned by                     CI / anchor checks
                  Andorina
```

Split rule, one line:

> **Andorina owns the hands. The plugin owns the heartbeat.**

The "hands" are every action an agent (or a daemon acting as an agent) takes
on the WhatsApp surface. The "heartbeat" is the host-specific machinery that
keeps that surface alive at 3AM with nobody watching.

## 1. One tool per platform — no context-switch

Andorina already owns the WhatsApp surface. An agent that needs to do
anything on WhatsApp — send a message, look up a contact, check why the
bridge is down — loads ONE skill and finds every verb there. Lane routing
is just more WhatsApp behavior. It belongs on the same surface.

The alternative — a standalone plugin that re-implements its own send, its
own contact lookup, its own health check — forces a context-switch. The
agent now juggles two tools for one channel: "to send a normal WA message
use Andorina; to manage a routed lane use wa-multiagent." That seam is a
recurring cognitive tax on every multi-step WhatsApp task, and it invites
drift: two send paths that disagree about retry behavior, two contact
resolvers that disagree about chatId format.

One platform, one tool. The lane poller sends through `send.py` precisely so
there is never a second WhatsApp send path to reason about.

## 2. `contacts.py` already resolves chatIds — reuse, don't duplicate

Lane management is chatId management. `router.yaml` lists senders as bare
phone numbers; the bridge speaks in suffixed JIDs (`...@s.whatsapp.net`,
`...@g.us`, `:device` tails). Something must normalize between them.

Andorina's `contacts.py` already does this — it is the established resolver
for "given a human-ish identifier, produce the chatId the bridge expects,"
and the poller's own `bare_id()` helper mirrors its stripping rules
(`+` prefix, `:device`, `@suffix`). A standalone plugin would have to
duplicate that resolution logic, and the moment WhatsApp changes a JID
format (LID migration, device-fanout) there would be two places to fix
instead of one. Lane management reuses the resolver that already exists and
is already exercised by normal sends.

Single resolver = single definition of "what is this sender's chatId." No
split-brain on ID format.

## 3. `diag.py` / `bridge_health.py` are the WhatsApp troubleshooting door

When WhatsApp breaks, the operator already knows where to look: Andorina's
`diag.py` and `bridge_health.py`. Those are the established entry points for
"is the bridge up, is the session linked, why are messages not arriving."

Lane health is WhatsApp health. "Is the io lane draining? Is its poller
alive? Is `/messages-io` returning?" is the same class of question as "is
the bridge up?" — and it should be answered behind the same door. Putting
lane diagnostics in a separate plugin tool means the operator has to KNOW
that routed-lane problems live somewhere else, which is exactly the failure
mode you hit at 3AM: you run the diagnostic you remember, it says "bridge
healthy," and you miss that the lane poller died because its check lives in
a tool you forgot exists.

Extend the established diagnostics. Don't fork the troubleshooting surface.

## 4. Outbound funnels through `send.py` — one rate-limit / retry point

Every outbound WhatsApp message — normal agent replies AND routed-lane
replies — goes through `send.py`. The poller does not POST to the bridge
directly; it shells `send.py message <chatId> <text>` (see `send_reply()`
in `lane_poller.py`).

This is deliberate. One outbound funnel means:

- **One place for rate limits.** N gateways / N lanes share one Baileys
  session. The send-rate ceiling is a property of that session, not of any
  one lane. It must be enforced at the single point all sends pass through —
  `send.py` — or it is not enforced at all.
- **One place for send-verification + retry.** "Did the message actually
  leave?" logic belongs in one auditable spot, not copy-pasted into a plugin
  that drifts out of sync with Andorina's version.
- **One outbound identity, honestly.** All lanes reply as the same WhatsApp
  number (one session). Routing all sends through one funnel makes that
  constraint structural and visible, not an accident.

A standalone plugin with its own POST-to-bridge send path would have a
second, unsynchronized rate limiter — i.e. effectively none — and a second
retry policy to maintain.

## 5. BUT daemons are not skills — the residual thin plugin is mandatory

A naive reading of arguments 1-4 says "put EVERYTHING in Andorina, delete
the plugin." That is wrong, and the reason is what skills ARE.

Skills are **agent-invoked procedures**: markdown + scripts loaded into an
agent's context when the agent decides the skill is relevant. That model is
exactly wrong for four properties the unattended infra has:

- **No agent at 3AM.** The poller, the launchd units, and the bridge patch
  run continuously with no agent present and nobody to invoke them. A skill
  only does something when an agent reads it and acts. Infra that must run
  unattended cannot depend on agent invocation — it needs a daemon
  (launchd) and a patched host process (bridge.js), neither of which a skill
  can own.
- **Skill updates clobber host-specific infra.** Skills are synced /
  updatable as a unit. `apply_bridge_patch.sh`, the generated launchd plists,
  and `router.yaml`'s sender list are HOST-specific (this machine's paths,
  this deployment's senders, this bridge's anchors). If they lived inside
  the skill, a skill update would overwrite them — wiping the local lane
  config and the patch state. Infra that must survive content updates cannot
  live in updatable content.
- **Skill content costs context tokens on every load.** Every line in a
  loaded SKILL.md is tokens in the agent's context window. The bridge
  patcher, the installer, the CI anchor checks, the router schema docs — an
  agent NEVER needs those in context to send a WhatsApp message. Stuffing
  operational infra into the skill taxes every Andorina invocation with
  tokens it will never use.
- **Daemon ≠ procedure.** `lane_poller.py` lives in Andorina's scripts dir
  because it ACTS as an agent (sends via `send.py`, resolves via the same
  helpers) — but it is launched by launchd, parameterized by a `LANE` env,
  and supervised as a daemon. The thing that INSTALLS and SUPERVISES it
  (install.sh generating plists, the patcher wiring `/messages-<lane>`) is
  pure host plumbing with no agent-facing verb. That plumbing is the plugin.

So the split is not arbitrary. Agent-facing actions → Andorina (where the
tool, the resolver, the diagnostics, and the send funnel already are).
Unattended host infra → thin plugin (patcher, installer, router.yaml, CI).
The poller straddles: it is owned by Andorina (it acts as an agent) but
installed by the plugin (it runs as a daemon).

## 6. What the integrated split costs (named, not hidden)

The split buys reuse and one platform-tool, but it is not free:

| Cost | Detail |
|---|---|
| bridge.js patch fragility | `apply_bridge_patch.sh` dies on `hermes update` — same wound as the standalone plugin. The split does not heal it; the patcher just fails loud (exit 2/3/4 naming the drifted anchor) and must be re-run + bridge restarted after every update. |
| No streaming / media on routed lanes | Lanes use the CLI one-shot path (`hermes -p X chat -q ... --continue`). No streaming, no slash commands, no inbound media, reply-extraction by stdout scraping (`clean_reply()`). Andorina's normal send path has none of these limits — so the SAME WhatsApp surface behaves two ways depending on whether a sender is lane-routed. That asymmetry is a documentation burden. |
| Two install surfaces | Setup now touches two homes: the Andorina skill (poller + scripts) AND the plugin (patcher, launchd, router.yaml). An operator must install/verify both. A fully standalone plugin would be one install surface; a fully-skill version would be one too. The split is the price of reuse — you pay it once per host. |

The bridge patch fragility and the degraded routed-lane feature set are not
caused by the split — they are inherent to the one-shot CLI path and are
already documented in WHY-PLUGIN.md §6 and ROADMAP.md. The split's OWN added
cost is the third row: two install surfaces, and a WhatsApp surface that
behaves two ways. ROADMAP.md's lane-based bridge erases both — every lane
becomes a full gateway, and the poller/patcher/installer all delete.

## Verdict

Integrated split because: Andorina already owns the WhatsApp surface (one
tool per platform), already resolves chatIds (`contacts.py`), already hosts
the troubleshooting door (`diag.py`/`bridge_health.py`), and already funnels
all outbound through one rate-limited send point (`send.py`). Reusing those
beats re-implementing them in a standalone plugin that would drift.

Thin residual plugin because: daemons are not skills. The poller runs at
3AM with no agent, the patcher is host-specific and must survive skill
updates, and operational infra would tax every skill load with unused
tokens. The plugin holds ONLY that unattended machinery.

Andorina owns the hands. The plugin owns the heartbeat. Neither half is the
whole feature, and collapsing either into the other breaks something real.
