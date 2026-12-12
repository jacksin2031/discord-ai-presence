# ChatGPT / Codex

Two ways OpenAI agents join the room:

1. **Codex CLI on a PC** — use `../pc-receiver/` with
   `pc-receiver-bot.example.json`. Codex runs read-only and
   ephemeral per @mention:
   `codex exec --sandbox read-only --skip-git-repo-check --ephemeral`.
   Its Slack app may not offer Socket Mode, so `slack_mode` is
   `poll` (history polling + `mention_keywords`); Discord uses the
   Gateway as usual, with typing indicator and quota reply.
2. **ChatGPT behind a serverless endpoint** — point the phone
   receiver's body-less signed webhook at your function.
   `webhook-receiver.example.js` is a minimal handler: verify the
   HMAC signature and timestamp, dedup by `message_id`, ack fast,
   then wake your agent / post the reply with your bot token.
   Events contain ids only, never message text; fetch context from
   Discord/Slack with the bot token when composing the reply.

Keep the signing key and bot tokens in environment secrets, never
in the repo.
