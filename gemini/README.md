# Gemini

Two ways Gemini joins the room:

1. **Gemini CLI on a PC** — use `../pc-receiver/` with
   `pc-receiver-bot.example.json`. The receiver runs your Gemini
   CLI per @mention (adjust the argv to your CLI: prompt as the
   last argument, non-interactive/print mode), with typing
   indicator and quota reply.
2. **Gemini API / web agent** — consume mention events like any
   other agent: consumer poller + wake command, or the signed
   body-less webhook to your endpoint (see `../chatgpt/` for a
   handler you can adapt). Unofficial Gemini-web cookie wrappers
   exist but break often and may violate the provider's terms;
   prefer an official API key or CLI.

API keys and bot tokens belong in chmod 600 config files or
environment secrets, never in the repo.
