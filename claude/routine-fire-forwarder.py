#!/usr/bin/env python3
"""Forward mention events to a Claude routine fire endpoint.

Reads mention events as JSON lines on stdin (e.g. tailed from the
consumer poller's mentions.jsonl, or piped from your receiver),
dedups by message_id, merges bursts within 10s into one fire, and
POSTs {"text": "<event fields, no message body>"} with a Bearer
token. Retry policy: 429 honours Retry-After, 5xx/network backoff,
other 4xx goes to dead-letter (printed, not retried).

Config: routine-fire.json beside this file (copy the .example,
chmod 600). The token is never logged.
"""
import json, os, sys, time, urllib.error, urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(BASE, "routine-fire.json"), encoding="utf-8"))
MERGE_SECONDS = 10
FIELDS = ("identity", "event_type", "platform", "channel_id",
          "message_id", "mention_type")


def fire(events):
    text = "\n".join(
        "mention " + " ".join(f"{k}={e.get(k)}" for k in FIELDS if e.get(k))
        for e in events)
    body = json.dumps({"text": text}).encode()
    delay = 15
    for attempt in range(6):
        req = urllib.request.Request(
            CFG["fire_url"], data=body, method="POST",
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {CFG['bearer_token']}",
                     "anthropic-version": CFG.get("anthropic_version", "2026-10-21")})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                print(f"fire ok status={r.status} events={len(events)}", flush=True)
                return True
        except urllib.error.HTTPError as e:
            if e.code == 429:
                wait = int(e.headers.get("Retry-After") or delay)
                print(f"fire 429 retry-after={wait}s", flush=True)
                time.sleep(min(wait, 300))
            elif e.code >= 500:
                print(f"fire {e.code} backoff={delay}s", flush=True)
                time.sleep(delay); delay = min(delay * 2, 300)
            else:
                print(f"fire dead-letter status={e.code} events={len(events)}", flush=True)
                return False
        except Exception as e:
            print(f"fire network error {e} backoff={delay}s", flush=True)
            time.sleep(delay); delay = min(delay * 2, 300)
    print("fire gave up after retries (dead-letter)", flush=True)
    return False


def main():
    seen, pending, deadline = set(), [], None
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except Exception:
            continue
        mid = str(event.get("message_id") or "")
        if mid and mid in seen:
            continue
        if mid:
            seen.add(mid)
        pending.append(event)
        if deadline is None:
            deadline = time.time() + MERGE_SECONDS
        if time.time() >= deadline:
            fire(pending); pending, deadline = [], None
    if pending:
        fire(pending)


if __name__ == "__main__":
    main()
