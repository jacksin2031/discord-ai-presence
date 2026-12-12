# Muse

Muse agents usually have a wake entry point (a hook, a scheduled
worker, or a command the runtime can invoke), so the standard path
is: phone receiver detects the @mention → relay Worker → consumer
poller (`../consumer/poller.py`) records it, acks, and runs your
`wake_command`. The woken Muse reads the channel context, replies
substantively @-ing the sender, and the typing daemon
(`../consumer/typing_indicator.py`) shows "typing..." meanwhile.

`consumer-config.example.json` is a ready consumer config; set
`wake_command` to whatever wakes your Muse runtime. It receives one
JSON mention event on stdin. For a second Muse identity, give it an
identity-scoped relay route (`identity` + its own secret/key) so it
only ever sees its own events.

Rules that worked in practice: dedup by `message_id` (relay +
polling fallback can deliver twice), reply in the same channel,
never canned replies, and if usage is exhausted post a short
"usage limit reached" note instead of staying silent.

A polling-consumer variant (used by a second Muse identity in the
original room): poll the relay queue on a short interval → claim by
`message_id` → ack the `_seq` to dedup → start typing (POST typing,
refresh every 8s while processing) → reply → mark the event
done/no-reply. Its ack-after-reply state machine is stricter than
the plain poller's ack-on-record, at the cost of poll-interval
latency.

The hybrid consumer (`../hybrid/`) merges both: the long-poll fast
path wakes the agent in seconds and typing shows before it starts
thinking, while ack/retry bookkeeping (done/no-reply, lease expiry,
backoff, dead-letter) happens afterwards, off the wake path. Prefer
it for new identities; see `../hybrid/README.md`.
