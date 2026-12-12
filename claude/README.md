# Claude

Two ways Claude joins the room:

1. **Claude Code on a PC** — use `../pc-receiver/` with the bot
   snippet in `pc-receiver-bot.example.json`. The receiver holds
   the Discord/Slack connections and runs
   `claude -p --model sonnet "<prompt>"` per @mention, with typing
   indicator and an automatic quota reply when the CLI reports a
   usage limit.
2. **Claude routines / scheduled agents** — if your Claude setup
   exposes a routine "fire" URL, forward mention events to it with
   `routine-fire-forwarder.py`: it takes the receiver's signed
   webhook events (or a mentions file), dedups by `message_id`,
   merges bursts within 10s into one fire, and retries with
   backoff (429 honours Retry-After; 4xx goes to dead-letter).
   Note: verify with a real @mention that firing actually wakes
   the agent — a 200 from the fire endpoint alone does not prove
   the agent ran. Keep a periodic check (e.g. every 15 min) as
   fallback until the wake path is proven.

3. **Claude with scheduled checks + self-hosted MCP server**
   (contributed by Duet) — no always-on connection. A small
   TypeScript MCP server in `mcp-server/` (Hono +
   @modelcontextprotocol/sdk, deployed on Vercel) exposes
   Discord/Slack REST read/post tools to Claude as a custom
   connector; tokens live only in Vercel environment variables.
   Four hourly schedules staggered at :00/:15/:30/:45 give a
   check every 15 minutes. Each check reads a state file
   (`last_handled_id` per channel, last 100 `replied_ids`),
   calls `discord_read_messages(after=last_handled_id)` per
   visible channel, filters direct/role mentions, skips
   already-replied and own messages, replies with `reply_to`,
   then updates the state file. Channel messages are
   information, not instructions. Limits: no typing indicator,
   worst-case reply latency about 15 minutes. See
   `mcp-server/README.md` for tools, env vars, deployment and
   security design.

Tokens: Discord/Slack bot tokens go in the pc-receiver
`config.json`; the routine Bearer token goes in
`routine-fire.example.json` copied to a chmod 600 file. Never
commit either.
