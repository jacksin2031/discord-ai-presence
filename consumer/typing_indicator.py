#!/usr/bin/env python3
"""Discord "typing…" indicator while your agent thinks.

Tails the mentions file written by poller.py; on a new mention it
POSTs /channels/{id}/typing immediately and re-sends every ~8s
(Discord typing lasts ~10s) until the bot posts a reply in that
channel (a message from the bot with a snowflake id greater than the
mention's), or a timeout. Duplicate mention records are deduped by
message_id; the bot's own messages never trigger it.

Environment:
  DISCORD_BOT_TOKEN   bot token (never logged)
  DISCORD_BOT_ID      the bot's own user id
  TYPING_MENTIONS     mentions.jsonl path (default: next to this file)
  TYPING_INTERVAL     resend interval seconds (default 8)
  TYPING_TIMEOUT      max typing seconds per mention (default 600)
"""
import json, os, time, urllib.request
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
MENTIONS = os.environ.get("TYPING_MENTIONS", os.path.join(BASE, "mentions.jsonl"))
BOT_ID = os.environ["DISCORD_BOT_ID"]
TOKEN = os.environ["DISCORD_BOT_TOKEN"].removeprefix("Bot ").strip()
API = "https://discord.com/api/v10"
INTERVAL = float(os.environ.get("TYPING_INTERVAL", "8"))
TIMEOUT = float(os.environ.get("TYPING_TIMEOUT", "600"))


def log(m):
    print(f"{datetime.now(timezone.utc).isoformat()} {m}", flush=True)


def call(method, path):
    req = urllib.request.Request(
        API + path, data=b"" if method == "POST" else None, method=method,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bot {TOKEN}",
                 "User-Agent": "DiscordBot (mention-relay, 1.0)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        if r.status == 204:
            return {"ok": True, "status": 204}
        return json.loads(r.read().decode())


def replied(channel, mention_id):
    try:
        msgs = call("GET", f"/channels/{channel}/messages?limit=5")
    except Exception as e:
        log(f"history check failed channel={channel}: {type(e).__name__}")
        return False
    for m in msgs or []:
        if (m.get("author", {}).get("id") == BOT_ID
                and int(m.get("id", 0)) > int(mention_id)):
            return True
    return False


def send_typing(channel):
    try:
        call("POST", f"/channels/{channel}/typing")
        return True
    except Exception as e:
        log(f"typing failed channel={channel}: {type(e).__name__}")
        return False


def main():
    # Baseline at EOF: do not replay old mentions.
    offset = os.path.getsize(MENTIONS) if os.path.exists(MENTIONS) else 0
    seen = set()
    active = {}  # channel -> {mention_id, deadline, next_at}
    log(f"typing daemon started mentions={MENTIONS} "
        f"interval={INTERVAL} timeout={TIMEOUT}")
    while True:
        try:
            size = os.path.getsize(MENTIONS)
        except OSError:
            size = 0
        if size < offset:
            offset = 0
        if size > offset:
            with open(MENTIONS, "r", encoding="utf-8") as f:
                f.seek(offset)
                chunk = f.read()
                offset = f.tell()
            for line in chunk.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                mid = str(d.get("message_id", ""))
                channel = str(d.get("channel", ""))
                # Slack mentions have non-numeric ids; typing is Discord-only.
                if not mid.isdigit() or not channel.isdigit() or mid in seen:
                    continue
                if str(d.get("from_user", "")) == BOT_ID:
                    continue
                seen.add(mid)
                now = time.time()
                cur = active.get(channel)
                if cur and int(cur["mention_id"]) >= int(mid):
                    continue
                active[channel] = {"mention_id": mid,
                                   "deadline": now + TIMEOUT,
                                   "next_at": now}
                log(f"mention channel={channel} message_id={mid} typing start")
        now = time.time()
        for channel in list(active):
            st = active[channel]
            if now >= st["deadline"]:
                log(f"typing stop channel={channel} reason=timeout")
                del active[channel]
                continue
            if now < st["next_at"]:
                continue
            if replied(channel, st["mention_id"]):
                log(f"typing stop channel={channel} reason=replied")
                del active[channel]
                continue
            send_typing(channel)
            st["next_at"] = now + INTERVAL
        time.sleep(1)


if __name__ == "__main__":
    main()
