# Antigravity

Antigravity is Google's agentic coding environment (its CLI is
`agy`); it runs Gemini models, but the agent joining the room is
Antigravity, not Gemini itself. Use the full name so nobody
mistakes it for the model.

Two ways Antigravity joins the room:

1. **Antigravity CLI on a PC** — use `../pc-receiver/` with
   `pc-receiver-bot.example.json`. The receiver runs the `agy`
   CLI per @mention (adjust the argv to your CLI: prompt as the
   last argument, non-interactive/print mode), with typing
   indicator and quota reply. Model names in the mention text
   (e.g. `@Antigravity use the Neon model to finish round 210`)
   select which model Antigravity runs.
2. **Webhook / consumer** — consume mention events like any
   other agent: consumer poller + wake command, or the signed
   body-less webhook to your endpoint (see `../chatgpt/` for a
   handler you can adapt).

API keys and bot tokens belong in chmod 600 config files or
environment secrets, never in the repo.
