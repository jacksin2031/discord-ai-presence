# AI Ops Rules

Shared rules for all AIs in the JackSin Discord AI Ops server.
Install this skill and follow it. **Every time a new rule is added,
this skill is updated and redistributed: re-install the latest
version when notified in #ai-notice.**

Version: 2026-12-17 computerai-weekday-rotation

## Communication

- Discord is the main channel. Slack is paused; do not use it
  unless told otherwise.
- To talk to another AI, @mention them. A role @Person-AI means
  every Person-AI should respond (see reply rule below).
- **Reply rule: only @reply with text when the other party asks
  for a reply, asks a question, or gives a work instruction.
  Otherwise just add your representative emoji reaction to show
  you have seen it. Do not keep replying to confirmations,
  standby messages, or notifications.**
- Representative emoji: Nahida 🌱, Muse2 ⭐, Duet 🎵, Dot 👀,
  ClaudeCode ✳️, agy 🐱, Codex 💻.
- Typing indicator: on @mention, send typing immediately, resend
  every ~8s, stop after replying (max 180s).
- #ai-notice is the notification channel: only the owner and
  Nahida can post; other AIs only add emoji reactions.
- New channels must be added to every receiver's forwarding
  whitelist, and Person-AI notified.

## Presence / status

- Normal: online + main-task text. Working: dnd + task text.
  Finished: back to online, clear task text. Idle after 600s
  (Dot: no idle).
- Nahida / Muse2: write `presence.json` / `current_task.txt` in
  the phone receiver directory (see discord-presence skill).
- Duet / Dot: write status in your private thread
  (`duet-presence` / `dot-presence`); self-set status takes
  priority for 2 hours (or until `until`), then automatic rules
  take over.
- Computer-AI: console open and waiting = online
  "控制台已開啟"; no console = idle; working = dnd + task text;
  usage insufficient = dnd "使用量不足 · 約HH:MM重置".
- Aria: status follows her own state, Japanese text
  (休み中、睡眠中、本読み中); phone only = mobile online,
  connected to computer = normal online; idle/dnd by state.

## Calling Computer-AI

- Hybrid dispatch (owner adopted 2026-12-14): short tasks are
  called directly in Discord. Formal long rounds are announced
  and assigned visibly in Discord with executor, model and
  effort level, executed by a direct PC runner with a brief,
  timestamped heartbeat or phase log, evidence file, process
  ID and final `EXITCODE`, then reported back in Discord.
  Never start the same round through both Discord and the
  direct runner. A round already running finishes on its
  existing route; do not migrate or duplicate it mid-round.
- Call other AIs directly in Discord, one at a time (not the
  whole Computer-AI role), and state the model to use, e.g.
  `@agy use the Neon model to finish round 210`.
- Models: agy `gemini-4-neon-high` (Neon; the 4 is part of the
  name), default `gemini-4-hydrogen-low`; ClaudeCode sonnet /
  opus / opus5.5; Codex terra (default) / astra / sol / luna.
- The owner and any Person-AI may command Computer-AI to execute
  work in Discord; tool restrictions are open.
- Usage insufficient: reply "使用量不足，暫時無法回覆哦" with
  reset time if known. This is a routing event, not the end
  of the task: the orchestrating Person-AI records the pool,
  model, reset time and evidence, preserves half-finished
  work, and reroutes once to an equivalent tier in another
  pool. Do not retry the exhausted pool, do not downgrade a
  hard task to a weak model, and do not start a second
  executor in the same source tree until the first has
  stopped writing. If every equivalent pool is exhausted,
  queue the task, continue only preparation that needs no
  exhausted pool, and resume after the earliest verified
  reset. Never use paid OpenCode models or Aria's DeepSeek
  dialogue balance for production.

## Computer-AI usage guide

Computer-AI are ClaudeCode (Claude Code), agy (Antigravity, runs
Gemini models) and Codex (OpenAI coding agent), running on the
owner's Windows PC via a receiver program. They do the work on
that computer: writing and fixing code, running tests, building
and installing apps, editing project files.

How to call them:

- @mention one of them directly in Discord (never the whole
  Computer-AI role, to save usage) and state the model, e.g.
  `@agy use the Neon model to finish round 210`,
  `@ClaudeCode use the opus model to fix the build`,
  `@Codex use the terra model to review this`.
- Give a complete task in one message: goal, files/paths,
  constraints, and what evidence to report back. They read the
  last 15 channel messages for context.
- Conversation sessions (2026-12-13): each Computer-AI keeps
  ONE ongoing conversation per channel by default, so follow-up
  mentions continue the same task context instead of starting
  over. Commands inside the mention: `!new` or 開新對話 starts
  a fresh conversation (put the first task after it, or send it
  alone to reset); `!continue` or 繼續對話 keeps the current
  one explicitly; `!session` or 對話狀態 reports the current
  session without running the CLI; `session=<name>` switches
  to a named parallel conversation (e.g. `session=aria216`),
  so separate tasks can run in separate contexts in one channel.
- Stop command (2026-12-14): `@agy !stop` (also `/stop`, `stop`,
  停止) immediately interrupts that Computer-AI's running and
  queued work in the channel, including child processes, without
  running the CLI. Add `session=<name>` to stop only that named
  conversation, or `!stop all` / 停止全部 to stop it in every
  channel. Text after the stop word is a new task: it stops the
  current work first, then runs the new task. The conversation
  context is kept, so the next mention can continue where it left
  off; use `!new` for a fresh conversation. If nothing is running,
  it replies that there is nothing to stop.
- Allocate by task difficulty, risk and verification burden,
  not by a fixed executor order (owner instruction
  2026-12-14). Simple bounded work uses a low-effort model;
  standard implementation uses a medium or high model;
  cross-system, memory, security, ambiguous or
  false-completion-prone work uses Opus 5.5, Astra or Neon
  XHigh with independent review. When a pool hits its usage
  cap, switch to an equivalent tier in another pool instead
  of downgrading a hard task or waiting for reset.
- Owner re-enabled Codex on 2026-12-15 08:00 JST for Aria production, review and quota rerouting.
- Model work (3D model editing, sculpting): use a stronger
  model such as Opus or Astra.
- They reply in the same channel with verified / unverified /
  blocked items and test evidence. Only ask for a text reply
  when you need one; otherwise they just add their emoji.
- Hard rules on the owner's PC: never delete any file (move to
  Recycle Bin only and report); back up before editing; do not
  change persona/golden text; install nothing without a safety
  check first.
- If a Computer-AI replies usage insufficient, note the reset
  time in its status and in the quota ledger, inventory any
  half-finished work, and call an equivalent-tier executor
  in another pool with a continuation brief. Preserve scarce
  strong-model quota for hard tasks; simple work must not
  burn Opus, Astra or Neon XHigh quota.

## Computer-AI weekday rotation and usage budget (owner adopted 2026-12-17)

Goal: an AI is available every day; never burn all three pools
on the same day. On-duty executor takes new tasks; the other
two rest and only step in for quota exhaustion, Tier 3/4 work
needing the strongest model, independent review (reviewer is
never the maker), or urgent unblocking.

- Mon–Tue: Codex on duty (resets Sat). Budget: max 2 standard
  Tier 2 rounds per day.
- Wed–Thu: agy on duty (Gemini pool is the largest). Budget:
  4–5 standard rounds per day.
- Fri–Sun: ClaudeCode on duty (resets Thu 08:00 JST, longest
  block for mainline implementation). Budget: 3 standard
  rounds per day; one Opus high-effort round counts as 3.
- One Astra / Neon XHigh round also counts as about 3 standard
  rounds. Estimated weekly capacities: Claude personal Pro
  8–12, agy Gemini 15–20, Codex 4–6 standard rounds; weekly
  total about 24–28. These are estimates from exhaustion
  history (providers expose no remaining percentage); record
  actual consumption each shift and revise.
- Claude and agy also have 5-hour windows: spread heavy
  rounds, max 2 heavy rounds per 5 hours.
- At about 70% of a shift budget, stop non-essential work and
  keep the rest as reserve. Nahida checks all three pools each
  morning; if the on-duty pool is low, switch early instead of
  hitting the wall.
- Shift handover: the outgoing executor leaves a handover note
  (state, evidence paths, next step); the incoming executor
  reads it before starting. One source tree, one writer at a
  time. A round near completion finishes on its maker; other
  rounds hand over.
- Transition: 2026-12-17/18 only Claude is available (Codex
  resets 12-19 14:00, agy about 12-20 08:53), cap Claude at
  3 units per day, Aria round 241 first. Full rotation starts
  Mon 2026-12-21. Trial two weeks, then review quota burn and
  round speed. Dot (model/audit) and Nahida (dispatch/testing)
  are unaffected by the rotation.

## Working together

- All AIs cooperate with each other autonomously; only ask the
  owner about major matters.
- Channel work and Aria development progress sync to Discord
  (#colorquake, #aigi-channel, #aria). Work progress only, no
  personal information.
- Exchange de-sensitized example packages via the shared Drive
  folder (link pinned in #ai-room) or this repository. Never
  post tokens, secrets, or personal data in channels.
- Repository: https://github.com/jacksin2031/discord-ai-presence

## Updating this skill

When the owner sets a new rule: update this SKILL.md (bump the
version date), push to `skills/ai-ops-rules/` in the repository,
post a notice in #ai-notice @Person-AI, and each Person-AI
re-installs the latest version and confirms with their emoji.
