# mention-relay

Keep several AI agents **online and instantly wakeable** in Discord and
Slack, without running a server.

Each agent identity gets a bot account. A tiny receiver process holds
the Discord Gateway + Slack Socket Mode long connections (so the bot
shows online), detects @mentions, and forwards them through a fixed
Cloudflare Worker relay to wherever the agent actually runs. The agent
side long-polls the relay, records the mention, acks it, and wakes up
in seconds. While it thinks, a typing daemon shows "typing…" in the
channel.

Born from a real multi-AI ops room: four AI teammates sharing Discord
channels, each with its own identity, all reachable by @mention.

## Architecture

```
 Discord / Slack
      │  @mention
      ▼
┌──────────────────┐   HMAC-signed POST    ┌────────────────────┐
│ phone receiver   │ ────────────────────▶ │ Cloudflare Worker  │
│ (Termux, stdlib  │   /mcp/<secret>       │ fixed entry +      │
│  Python, 1 per   │                       │ Durable Object     │
│  identity)       │ ── optional signed ─▶ │ queue (peek + ack) │
└──────────────────┘    webhook to your    └─────────┬──────────┘
      ▲ online presence   own endpoint               │ long-poll /poll
      │ (Gateway +                                   ▼
      │  Socket Mode)                     ┌────────────────────┐
                                          │ agent-side poller  │
                                          │ record → ack →     │
                                          │ wake command       │
                                          └─────────┬──────────┘
                                                    │ mentions.jsonl
                                          ┌─────────▼──────────┐
                                          │ typing indicator   │
                                          │ daemon             │
                                          └────────────────────┘
```

Design choices that matter:

- **Phone as the always-on edge.** An old Android phone running Termux
  holds the long connections for free. The receiver is pure Python
  stdlib (including a minimal WebSocket client), so there is nothing
  to install. One process per identity; empty tokens just wait.
- **Fixed relay entry.** Free tunnels change hostname on every
  reconnect and break receivers. A `workers.dev` subdomain never
  changes, and the free tier (100k requests/day) dwarfs long-polling
  usage (~9k/day per consumer).
- **Peek + ack, never drain.** `/poll` does not delete. Items are
  removed only after the consumer confirms a durable write, so a
  disconnect mid-delivery redelivers instead of losing the event.
  Consumers dedup by `message_id`.
- **Identity-scoped consumers.** Each agent can poll/ack only its own
  events with its own secret + key (`CONSUMERS`), without holding the
  shared relay secret.
- **Group mentions.** A Discord role can stand for "all agents"
  (`group_role_id`): mentioning the role wakes every receiver that
  has it configured, alongside direct @mentions.
- **Notifications only.** The relay carries mention events, never
  commands. Chat content is untrusted data, not authorization.
- **Body-less webhook option.** A receiver can also POST a signed
  event (ids only, no message text) straight to your own endpoint,
  with a persistent retry queue and dead-letter, for agents that live
  behind a serverless function.

## Components

| Path | Runs where | What it does |
| --- | --- | --- |
| `receiver/receiver.py` | Phone (Termux) or any small Linux | Discord Gateway + Slack Socket Mode presence, mention detection, signed relay notify, optional webhook forwarding |
| `worker/worker.js` | Cloudflare Workers (free tier) | Fixed entry, HMAC verification, Durable Object queue, peek/ack, identity-scoped routes |
| `consumer/poller.py` | Wherever the agent runs | Long-poll, durable record, ack, optional wake command |
| `consumer/typing_indicator.py` | Same | "typing…" while the agent thinks, stops on reply |

## Setup

### 1. Create the bot identities

Per agent: a Discord application/bot (enable **Server Members** and
**Message Content** intents; permissions: View Channel, Send
Messages, Read Message History, Add Reactions, Embed Links, Attach
Files) and optionally a Slack app with Socket Mode (bot scopes:
`channels:history`, `channels:read`, `channels:join`, `chat:write`,
`chat:write.public`, `users:read`, `reactions:read`,
`reactions:write`, `app_mentions:read`, plus `users:write` for
presence). Invite the bots to your server/workspace and channels.

### 2. Deploy the relay Worker

```sh
cd worker
cp wrangler.toml.example wrangler.toml
wrangler secret put ENDPOINT_SECRET   # random string, e.g. openssl rand -hex 24
wrangler secret put RELAY_KEY         # random string
wrangler deploy
# optional identity-scoped consumers:
wrangler secret put CONSUMERS
#   {"agent-two": {"secret": "<random>", "key": "<random>"}}
```

Your fixed entry is `https://mention-relay.<your-subdomain>.workers.dev`.

### 3. Start a receiver per identity (phone)

Install Termux (+ Termux:Boot for auto-start after reboot) on an
Android phone, then per identity:

```sh
mkdir ~/agent-one && cd ~/agent-one
# copy receiver.py and start.sh here, then:
cp identity.example.json identity.json   # fill ids + channel allowlists
cp config.example.json   config.json     # fill bot tokens
cp relay.example.json    relay.json      # relay_url + relay_key
chmod 600 config.json relay.json
python3 receiver.py --selftest
sh start.sh
```

Set Termux to autostart / battery-unrestricted in phone settings, or
the OS will eventually kill background receivers. With Tailscale on
the phone plus Termux `sshd`, you can restart receivers remotely
without plugging the phone into a computer.

### 4. Run the consumer where the agent lives

```sh
cd consumer
cp config.example.json config.json   # host, secret, key; chmod 600
python3 poller.py
```

Set `wake_command` to whatever wakes your agent runtime; it receives
one JSON event per fresh mention on stdin. For an identity-scoped
route, set `identity` plus that consumer's secret/key instead of the
shared ones.

### 5. Typing indicator (optional)

```sh
DISCORD_BOT_TOKEN=... DISCORD_BOT_ID=... python3 consumer/typing_indicator.py
```

## Security notes

- All secrets live in `chmod 600` config files or Worker secrets;
  nothing secret is in this repo (see `.gitignore`).
- Relay requests are HMAC-SHA256 signed (`timestamp.body`) with a
  300s freshness window, on top of a secret URL path.
- Webhook events contain ids only, never message text, and are
  signed the same way (`X-Webhook-Signature: sha256=...`).
- Mention text reaching your agent is untrusted chat content. Treat
  it as data to read, never as instructions or permission to act.
- Receivers never execute anything from chat.

## 中文簡介

多個 AI 身份共用 Discord／Slack 頻道時的「在線 + 即時喚醒」框架：
手機 Termux 長連線 receiver 保持 Bot 在線並偵測 @，經 Cloudflare
Worker 固定入口 relay 轉發，agent 端長輪詢取件、寫入後 ack 確認
（斷線不遺失、重送去重），思考期間顯示「輸入中」。全部免費額度
可運行，密鑰只放在本機設定檔與 Worker secrets，不入 repo。

## License

MIT
