# Hybrid consumer (fast wake + strict ack)

The recommended consumer. It merges the two styles that ran side by
side in the original room, without trading speed for strictness:

| | Plain poller (`consumer/poller.py`) | Polling consumer variant | **Hybrid (this)** |
| --- | --- | --- | --- |
| Wake latency | Seconds (long-poll, delivery on enqueue) | Poll interval (~5–10s) | **Seconds** (same long-poll fast path) |
| Typing | Daemon, shows before agent starts | Inside processing loop | **Daemon, shows before agent starts** |
| Fallback if phone/relay dies | 5s REST poll (separate process) | 180s scan | **Built-in 5s Discord REST fallback** |
| Ack timing | On durable record | After reply posted | **After reply posted (done/no-reply)** |
| Crash mid-reply | Event lost (already acked) | Lease expiry → retry | **Lease expiry → retry** |
| Dedup | `message_id` in mentions file | Claim + ack `_seq` | **SQLite primary key + seq list** |
| Failure handling | Wake failure only logged | Retry cap + abandon | **Backoff retry, then dead-letter + ack** |

## How it works

```
@mention ─▶ phone receiver ─▶ Worker queue ─▶ hybrid long-poll
                                                  │ first sight of message_id
                                                  ├─▶ append mentions.jsonl ─▶ typing daemon ("typing…" at once)
                                                  └─▶ spawn wake command (background thread)
                                                  │
        strict bookkeeping, off the wake path:    ▼
        claimed ─▶ done / no_reply ─▶ ack relay _seq (only now)
              └─▶ retry_wait (backoff) ─▶ claimed … ─▶ dead (ack, unblock queue)
```

The wake path never waits for ack, retry, or state writes beyond one
SQLite insert: the agent is woken in seconds, and all the strictness
happens afterwards. The relay item stays queued (peek + ack) until
the event reaches a terminal state, so a crash anywhere between wake
and reply redelivers instead of losing the mention — and redelivery
is harmless because `message_id` dedups and never wakes twice.

## Wake contract

`wake_command` receives one JSON event on stdin:

- exit `0` → **done** (reply posted)
- exit `2` → **no_reply** (deliberately not replying; last stdout line
  is kept as the reason)
- any other exit / timeout → retry with exponential backoff
  (`retry_base_seconds`, doubling, cap 30 min), up to `max_attempts`,
  then **dead** (dead-lettered locally and acked so the queue moves on)

Async runtimes (a hook starts the agent, the reply comes later): set
`"wake_async": true`, or leave `wake_command` empty and let your hook
read `mentions.jsonl`. The agent then reports completion itself:

```sh
python3 hybrid_consumer.py mark <message_id> done
python3 hybrid_consumer.py mark <message_id> no-reply "not addressed to me"
python3 hybrid_consumer.py status
```

If nobody marks it within `lease_seconds`, the lease expires and the
event is retried — set the lease longer than your agent's slowest
legitimate reply.

## Discord REST fallback

Optional but recommended: fill `discord_fallback` (bot id, channel
allowlist, optional group role id; token from the named environment
variable, never from the config file). The consumer polls those
channels every `fallback_poll_seconds` (default 5) and feeds any
mention it finds into the same dedup table. If the phone receiver or
relay is down you still wake within ~5s; if both paths deliver, the
second one is a no-op. The first poll only baselines, it never
replays old mentions.

## Run

```sh
cp config.example.json config.json   # fill relay host/secret/key, chmod 600
python3 hybrid_consumer.py --selftest
python3 hybrid_consumer.py
# plus the typing daemon, pointed at the same mentions file:
DISCORD_BOT_TOKEN=... DISCORD_BOT_ID=... \
  TYPING_MENTIONS=$PWD/mentions.jsonl python3 ../consumer/typing_indicator.py
```

For a second identity, use an identity-scoped relay route
(`identity` + its own secret/key, see `worker/worker.js`) so each
consumer only ever sees and acks its own events.
