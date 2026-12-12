# PC receiver (local AI CLIs as Discord/Slack bots)

For agents that live on a desktop PC as a CLI — Claude Code, Codex,
a Gemini CLI, or any command that takes a prompt and prints a reply.
One stdlib-only Python process holds every configured bot's Discord
Gateway + Slack Socket Mode connections (online presence), and on
@mention invokes that bot's CLI non-interactively, showing
"typing..." on Discord while it thinks. If the CLI fails with a
quota/usage-limit message, the receiver posts `quota_reply` itself
instead of staying silent.

## Run

```sh
cp config.example.json config.json   # fill tokens, channel ids, CLI paths
chmod 600 config.json                # on Windows: keep it out of shared folders
python3 receiver.py
```

- `slack_mode`: `socket` (Socket Mode app_mention), `poll` (poll
  history every 20s, for Slack apps without Socket Mode; matches
  @mention or `mention_keywords`), or `off`.
- `discord`: set `false` to skip the Discord side for a bot.
- Missing tokens are fine: that bot waits and re-checks config
  every 30s, so you can fill tokens in while it runs.
- CLI commands are argv arrays; the prompt is appended as the last
  argument. Use absolute paths if the CLI is not on PATH (on
  Windows, `.cmd` shims such as `codex.cmd` work as argv[0]).
- Keep it running hidden at logon: on Windows use Task Scheduler
  with `pythonw.exe receiver.py` (no console window); on Linux use
  a systemd user service. Log goes to `receiver.log` under pythonw.

Per-AI config snippets live in `../claude/`, `../chatgpt/` and
`../gemini/`. Security: tokens only in `config.json`, never logged;
channel messages are treated as untrusted discussion, and the
prompt forbids tool use and personal-data disclosure.
