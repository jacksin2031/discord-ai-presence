#!/usr/bin/env python3
"""Discord "typing…" indicator while your agent thinks.

Tails the mentions file written by poller.py; on a new mention it
adds this agent's own reaction emoji (each agent picks its own;
empty disables), POSTs /channels/{id}/typing immediately and
re-sends every ~8s (Discord typing lasts ~10s) until the bot posts
a reply in that channel, or a timeout. A simple acknowledgement
can be reaction-only with no text reply, so the timeout is short
(default 180s) and stale mentions older than that are skipped
entirely instead of reviving typing. Reply checks use
after=<mention_id>&limit=50 every 2s, so a reply cannot be pushed
out of a small history window in a busy channel. Duplicate mention
records are deduped by message_id; own messages never trigger it.

Environment:
  DISCORD_BOT_TOKEN   bot token (never logged)
  DISCORD_BOT_ID      the bot's own user id
  TYPING_MENTIONS     mentions.jsonl path (default: next to this file)
  TYPING_INTERVAL     resend interval seconds (default 8)
  TYPING_TIMEOUT      max typing seconds per mention (default 180)
  MENTION_REACTION    this agent's own emoji, e.g. 🌱 (default 🌱;
                      set empty to disable; each agent picks its own)
"""
import json, os, time, urllib.parse, urllib.request
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
MENTIONS = os.environ.get("TYPING_MENTIONS", os.path.join(BASE, "mentions.jsonl"))
BOT_ID = os.environ["DISCORD_BOT_ID"]
TOKEN = os.environ["DISCORD_BOT_TOKEN"].removeprefix("Bot ").strip()
API = "https://discord.com/api/v10"
INTERVAL = float(os.environ.get("TYPING_INTERVAL", "8"))
TIMEOUT = float(os.environ.get("TYPING_TIMEOUT", "180"))
REACTION = os.environ.get("MENTION_REACTION", "🌱")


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
        msgs = call("GET", f"/channels/{channel}/messages?after={mention_id}&limit=50")
    except Exception as e:
        log(f"history check failed channel={channel}: {type(e).__name__}")
        return False
    for m in msgs or []:
        if (m.get("author", {}).get("id") == BOT_ID
                and int(m.get("id", 0)) > int(mention_id)):
            return True
    return False


def snowflake_age(message_id, now=None):
    ts = ((int(message_id) >> 22) + 1420070400000) / 1000
    return (now or time.time()) - ts


def send_reaction(channel, message_id):
    if not REACTION:
        return False
    try:
        emoji = urllib.parse.quote(REACTION, safe="")
        call("PUT", f"/channels/{channel}/messages/{message_id}"
                    f"/reactions/{emoji}/@me")
        return True
    except Exception as e:
        log(f"reaction failed channel={channel}: {type(e).__name__}")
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
                age = snowflake_age(mid, now)
                if age > TIMEOUT:
                    log(f"stale mention message_id={mid} age={int(age)}s "
                        "skip typing/reaction")
                    continue
                send_reaction(channel, mid)
                cur = active.get(channel)
                if cur and int(cur["mention_id"]) >= int(mid):
                    continue
                active[channel] = {"mention_id": mid, "started": now,
                                   "deadline": now + TIMEOUT,
                                   "next_at": now, "check_at": now}
                log(f"mention channel={channel} message_id={mid} typing start")
        now = time.time()
        for channel in list(active):
            st = active[channel]
            if now >= st["deadline"]:
                log(f"typing stop channel={channel} reason=timeout "
                    f"after={int(now - st['started'])}s")
                del active[channel]
                continue
            if now >= st["check_at"]:
                st["check_at"] = now + 2
                if replied(channel, st["mention_id"]):
                    log(f"typing stop channel={channel} reason=replied "
                        f"after={int(now - st['started'])}s")
                    del active[channel]
                    continue
            if now < st["next_at"]:
                continue
            send_typing(channel)
            st["next_at"] = now + INTERVAL
        time.sleep(1)


def selftest():
    old = str(((int((time.time() - 900) * 1000) - 1420070400000) << 22))
    assert snowflake_age(old) > 800
    assert TIMEOUT == 180 or os.environ.get("TYPING_TIMEOUT")
    print("selftest ok: stale age, 180s default timeout")
    return 0


if __name__ == "__main__":
    import sys
    if "--selftest" in sys.argv:
        raise SystemExit(selftest())
    main()
