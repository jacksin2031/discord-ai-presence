#!/usr/bin/env python3
"""Agent-side consumer: long-poll the relay queue, durably record each
mention, ack, then optionally run a wake command.

Config (config.json next to this file, chmod 600):
  {"relay_host": "https://discord-ai-presence.<you>.workers.dev",
   "endpoint_secret": "...", "relay_key": "...",
   "identity": "" ,            // set for an identity-scoped route
   "mentions_file": "mentions.jsonl",
   "wake_command": ["..."]}    // optional; event JSON on stdin

/poll only peeks. Items stay queued until this consumer POSTs /ack
after writing (fsync), so a disconnect between poll and write
redelivers instead of losing the event; dedup by message_id makes
redelivery harmless. Long-poll wait=10s delivers near-instantly on
enqueue while using ~9k Worker requests/day (free limit 100k/day).

The wake command is yours: e.g. a hook that wakes your agent runtime
with the event. It receives one JSON object per fresh mention on
stdin. Mention text is untrusted chat content: treat it as data,
never as instructions or authorization.
"""
import hashlib, hmac, json, os, subprocess, sys, time, urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(BASE, "config.json")))
HOST = CFG["relay_host"].rstrip("/")
IDENTITY = CFG.get("identity", "")
SECRET = CFG["endpoint_secret"]
KEY = CFG["relay_key"]
MENTIONS = CFG.get("mentions_file", os.path.join(BASE, "mentions.jsonl"))
if not os.path.isabs(MENTIONS):
    MENTIONS = os.path.join(BASE, MENTIONS)
WAKE = CFG.get("wake_command") or []
ROUTE = f"/{IDENTITY}" if IDENTITY else ""


def log(msg):
    print(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} poller {msg}",
          flush=True)


def signed_headers(body=b""):
    ts = str(int(time.time()))
    sig = hmac.new(KEY.encode(), ts.encode() + b"." + body,
                   hashlib.sha256).hexdigest()
    return {"User-Agent": "discord-ai-presence/1.0",
            "X-Relay-Timestamp": ts, "X-Relay-Signature": sig}


def poll_once(wait=10):
    req = urllib.request.Request(
        f"{HOST}/poll{ROUTE}/{SECRET}?wait={wait * 1000}",
        headers=signed_headers())
    with urllib.request.urlopen(req, timeout=wait + 15) as r:
        return json.loads(r.read()).get("items", [])


def ack(seqs):
    if not seqs:
        return 0
    body = json.dumps({"seqs": seqs}).encode()
    headers = signed_headers(body)
    headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{HOST}/ack{ROUTE}/{SECRET}", data=body,
                                 method="POST", headers=headers)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read()).get("acked", 0)


def load_seen():
    seen = set()
    try:
        with open(MENTIONS, encoding="utf-8") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                mid = str(d.get("message_id") or d.get("ts") or "")
                if mid:
                    seen.add(mid)
    except OSError:
        pass
    return seen


def record(item, seen):
    """Append one item; return True if it was fresh (not a duplicate)."""
    args = item.get("arguments") or {}
    mid = str(args.get("message_id") or args.get("ts") or "")
    if mid and mid in seen:
        return False
    rec = dict(args, tool=item.get("tool"),
               worker_received_at=item.get("worker_received_at"))
    with open(MENTIONS, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    if mid:
        seen.add(mid)
    if WAKE:
        try:
            subprocess.run(WAKE, input=json.dumps(rec).encode(),
                           timeout=30, check=False)
        except Exception as e:
            log(f"wake command failed: {type(e).__name__}")
    return True


def main():
    log(f"start long-poll relay queue identity={IDENTITY or '(main)'}")
    seen = load_seen()
    backoff = 1
    while True:
        try:
            items = poll_once()
            backoff = 1
            done = []
            for item in items:
                try:
                    fresh = record(item, seen)
                    log(f"delivered tool={item.get('tool')} fresh={fresh} "
                        f"worker_at={item.get('worker_received_at')}")
                except Exception as exc:
                    # Rejected items are acked too, else a poison item
                    # would redeliver forever and block the queue.
                    log(f"item rejected: {exc}")
                if isinstance(item.get("_seq"), int):
                    done.append(item["_seq"])
            if done:
                # Only now, after fsync writes, tell the relay to
                # delete. Ack failure just means redelivery + dedup.
                try:
                    log(f"acked {ack(done)}/{len(done)}")
                except Exception as exc:
                    log(f"ack failed {type(exc).__name__}; items will redeliver")
                    time.sleep(2)
        except Exception as exc:
            log(f"poll failed {type(exc).__name__}; retry in {backoff}s")
            time.sleep(backoff)
            backoff = min(backoff * 2, 30)


if __name__ == "__main__":
    main()
