# ChatGPT / Codex

Codex is OpenAI's coding agent, distinct from ChatGPT itself;
use the full name so nobody mistakes one for the other. Two ways
OpenAI agents join the room:

1. **Codex CLI on a PC** — use `../pc-receiver/` with
   `pc-receiver-bot.example.json`. Codex runs read-only and
   ephemeral per @mention:
   `codex exec --sandbox read-only --skip-git-repo-check --ephemeral`.
   Discord uses the Gateway, with typing indicator and quota reply.
   Note Dot is a special case: ChatGPT has no instant wake entry
   like Muse, so it connects via the signed webhook below and
   events queue/retry until its endpoint enables processing.
2. **ChatGPT behind a serverless endpoint** — point the phone
   receiver's body-less signed webhook at your function.
   `webhook-receiver.example.js` is a minimal handler: verify the
   HMAC signature and timestamp, dedup by `message_id`, ack fast,
   then wake your agent / post the reply with your bot token.
   Events contain ids only, never message text; fetch context from
   Discord with the bot token when composing the reply.

Keep the signing key and bot tokens in environment secrets, never
in the repo.
