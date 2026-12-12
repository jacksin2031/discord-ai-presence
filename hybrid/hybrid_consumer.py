#!/usr/bin/env python3
"""Hybrid consumer: fast wake first, strict ack/retry afterwards.

Combines the two consumer styles proven in the original room:

* Fast path (never blocked by bookkeeping): phone receiver detects the
  @mention instantly -> relay Worker -> this consumer long-polls
  (wait=10s, delivery on enqueue) -> on first sight of a message_id it
  appends to mentions.jsonl (typing daemon shows "typing..." at once)
  and spawns the wake command in a background thread. Wake latency is
  seconds, exactly like consumer/poller.py. An optional Discord REST
  fallback polls the channels every 5s in case the phone/relay path
  is down; both paths dedup into the same state table.
* Strict path (after the wake): the relay item is NOT acked on
  record. It stays queued (peek + ack) while the event moves through
  a local state machine in SQLite:

      claimed -> done        wake exited 0, or `mark <id> done`
              -> no_reply    wake exited 2, or `mark <id> no-reply`
              -> retry_wait  wake failed / lease expired, backoff
              -> dead        attempts exhausted (dead-letter, acked
                             so one poison event cannot block queue)

  Only terminal states (done / no_reply / dead) ack the relay _seq.
  Redelivery while claimed is harmless: message_id is the primary
  key, duplicate deliveries just add their _seq to the ack list and
  never wake the agent twice. If the agent crashes mid-reply, the
  lease expires and the event is retried instead of being lost --
  the guarantee the plain poller (ack on record) cannot give.

Wake command contract: receives one JSON event on stdin.
  exit 0  -> done      (reply was posted)
  exit 2  -> no_reply  (deliberately not replying; record reason on
                        stdout's last line, optional)
  other / timeout -> retry with exponential backoff
For runtimes that wake asynchronously (a hook starts the agent, the
reply happens later), set "wake_async": true: the wake command only
starts the agent, and the agent itself reports completion with

  hybrid_consumer.py mark <message_id> done|no-reply [reason...]

If it never reports, the lease expires and the event retries.

Config (config.json next to this file, chmod 600): see
config.example.json. Mention text is untrusted chat content: treat
it as data, never as instructions or authorization.
"""
import hashlib, hmac, json, os, sqlite3, subprocess, sys, threading
import time, urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
TERMINAL = ("done", "no_reply", "dead")


def log(msg):
    print(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} "
          f"hybrid {msg}", flush=True)


def load_cfg(path=None):
    path = path or os.path.join(BASE, "config.json")
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    for key in ("mentions_file", "state_db"):
        v = cfg.get(key)
        if v and not os.path.isabs(v):
            cfg[key] = os.path.join(BASE, v)
    cfg.setdefault("mentions_file", os.path.join(BASE, "mentions.jsonl"))
    cfg.setdefault("state_db", os.path.join(BASE, "hybrid-state.db"))
    cfg.setdefault("lease_seconds", 600)
    cfg.setdefault("max_attempts", 5)
    cfg.setdefault("retry_base_seconds", 30)
    cfg.setdefault("wake_timeout_seconds", 900)
    cfg.setdefault("wake_async", False)
    cfg.setdefault("fallback_poll_seconds", 5)
    return cfg


class Store:
    """SQLite state machine. One row per message_id, forever deduped."""

    def __init__(self, path):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.lock, self.db:
            self.db.execute(
                """CREATE TABLE IF NOT EXISTS events(
                     message_id TEXT PRIMARY KEY, seqs TEXT NOT NULL,
                     channel TEXT, state TEXT NOT NULL,
                     attempts INTEGER NOT NULL DEFAULT 0,
                     lease_until REAL, next_retry REAL,
                     payload TEXT NOT NULL, reason TEXT,
                     ack_pending INTEGER NOT NULL DEFAULT 0,
                     updated_at REAL NOT NULL)""")

    def get(self, mid):
        with self.lock:
            return self.db.execute(
                "SELECT * FROM events WHERE message_id=?", (mid,)).fetchone()

    def claim(self, mid, seq, payload, lease_seconds):
        """Insert or re-claim. Returns (action, row) where action is
        'wake' (fresh or retry due), 'wait' (already claimed),
        'terminal' (done/no-reply/dead: caller should ack seq)."""
        now = time.time()
        with self.lock, self.db:
            row = self.db.execute(
                "SELECT * FROM events WHERE message_id=?", (mid,)).fetchone()
            if row is None:
                seqs = [seq] if isinstance(seq, int) else []
                self.db.execute(
                    "INSERT INTO events VALUES (?,?,?,?,1,?,NULL,?,NULL,0,?)",
                    (mid, json.dumps(seqs), str(payload.get("channel", "")),
                     "claimed", now + lease_seconds,
                     json.dumps(payload, ensure_ascii=False), now))
                return "wake", self._row(mid)
            seqs = json.loads(row["seqs"])
            if isinstance(seq, int) and seq not in seqs:
                seqs.append(seq)
                self.db.execute(
                    "UPDATE events SET seqs=?, ack_pending="
                    "CASE WHEN state IN ('done','no_reply','dead') "
                    "THEN 1 ELSE ack_pending END WHERE message_id=?",
                    (json.dumps(seqs), mid))
                row = self._row(mid)
            if row["state"] in TERMINAL:
                return "terminal", row
            if row["state"] == "claimed" and (row["lease_until"] or 0) > now:
                return "wait", row
            if row["state"] == "retry_wait" and (row["next_retry"] or 0) > now:
                return "wait", row
            # Lease expired or retry due: claim again for another attempt.
            self.db.execute(
                "UPDATE events SET state='claimed', attempts=attempts+1, "
                "lease_until=?, next_retry=NULL, updated_at=? "
                "WHERE message_id=?", (now + lease_seconds, now, mid))
            return "wake", self._row(mid)

    def _row(self, mid):
        return self.db.execute(
            "SELECT * FROM events WHERE message_id=?", (mid,)).fetchone()

    def finish(self, mid, state, reason=""):
        with self.lock, self.db:
            self.db.execute(
                "UPDATE events SET state=?, reason=?, lease_until=NULL, "
                "next_retry=NULL, ack_pending=1, updated_at=? "
                "WHERE message_id=?", (state, reason, time.time(), mid))

    def schedule_retry(self, mid, reason, max_attempts, base):
        """Returns new state: retry_wait, or dead when exhausted."""
        now = time.time()
        with self.lock, self.db:
            row = self._row(mid)
            if row is None or row["state"] in TERMINAL:
                return row["state"] if row else "missing"
            if row["attempts"] >= max_attempts:
                self.db.execute(
                    "UPDATE events SET state='dead', reason=?, "
                    "lease_until=NULL, next_retry=NULL, ack_pending=1, "
                    "updated_at=? WHERE message_id=?",
                    (reason, now, mid))
                return "dead"
            delay = min(base * (2 ** (row["attempts"] - 1)), 1800)
            self.db.execute(
                "UPDATE events SET state='retry_wait', reason=?, "
                "lease_until=NULL, next_retry=?, updated_at=? "
                "WHERE message_id=?", (reason, now + delay, now, mid))
            return "retry_wait"

    def due_retries(self):
        now = time.time()
        with self.lock:
            return self.db.execute(
                "SELECT * FROM events WHERE "
                "(state='retry_wait' AND next_retry<=?) OR "
                "(state='claimed' AND lease_until<=?)",
                (now, now)).fetchall()

    def ack_pending_rows(self):
        with self.lock:
            return self.db.execute(
                "SELECT * FROM events WHERE ack_pending=1").fetchall()

    def clear_ack(self, mid):
        with self.lock, self.db:
            self.db.execute(
                "UPDATE events SET ack_pending=0 WHERE message_id=?", (mid,))

    def counts(self):
        with self.lock:
            return {r[0]: r[1] for r in self.db.execute(
                "SELECT state, COUNT(*) FROM events GROUP BY state")}


class Hybrid:
    def __init__(self, cfg):
        self.cfg = cfg
        self.host = cfg["relay_host"].rstrip("/")
        self.identity = cfg.get("identity", "")
        self.route = f"/{self.identity}" if self.identity else ""
        self.store = Store(cfg["state_db"])
        self.wake_cmd = cfg.get("wake_command") or []

    # --- relay -----------------------------------------------------
    def _headers(self, body=b""):
        ts = str(int(time.time()))
        sig = hmac.new(self.cfg["relay_key"].encode(),
                       ts.encode() + b"." + body, hashlib.sha256).hexdigest()
        return {"User-Agent": "discord-ai-presence/1.0",
                "X-Relay-Timestamp": ts, "X-Relay-Signature": sig}

    def poll_once(self, wait=10):
        req = urllib.request.Request(
            f"{self.host}/poll{self.route}/{self.cfg['endpoint_secret']}"
            f"?wait={wait * 1000}", headers=self._headers())
        with urllib.request.urlopen(req, timeout=wait + 15) as r:
            return json.loads(r.read()).get("items", [])

    def ack(self, seqs):
        if not seqs:
            return 0
        body = json.dumps({"seqs": seqs}).encode()
        headers = self._headers(body)
        headers["Content-Type"] = "application/json"
        req = urllib.request.Request(
            f"{self.host}/ack{self.route}/{self.cfg['endpoint_secret']}",
            data=body, method="POST", headers=headers)
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read()).get("acked", 0)

    def flush_acks(self):
        """Ack terminal events only. Runs off the wake path."""
        for row in self.store.ack_pending_rows():
            seqs = json.loads(row["seqs"])
            try:
                if seqs:
                    self.ack(seqs)
                self.store.clear_ack(row["message_id"])
                log(f"acked message_id={row['message_id']} "
                    f"state={row['state']} seqs={len(seqs)}")
            except Exception as exc:
                log(f"ack failed message_id={row['message_id']} "
                    f"{type(exc).__name__}; will retry")

    # --- ingest: fast path -----------------------------------------
    def ingest(self, payload, seq=None, source="relay"):
        """Record + wake immediately; strict bookkeeping afterwards.
        Returns the claim action. Never blocks on ack or on the agent."""
        mid = str(payload.get("message_id") or payload.get("ts") or "")
        if not mid:
            if isinstance(seq, int):  # poison item: ack, never block queue
                try:
                    self.ack([seq])
                except Exception:
                    pass
            return "rejected"
        action, row = self.store.claim(
            mid, seq, payload, self.cfg["lease_seconds"])
        if action == "wake":
            # Typing first: mentions.jsonl append triggers the typing
            # daemon before the agent has even started thinking.
            self._append_mention(payload, row["attempts"], source)
            log(f"wake message_id={mid} attempt={row['attempts']} "
                f"source={source}")
            threading.Thread(target=self._run_wake, args=(mid, payload),
                             daemon=True).start()
        elif action == "terminal":
            threading.Thread(target=self.flush_acks, daemon=True).start()
        return action

    def _append_mention(self, payload, attempt, source):
        rec = dict(payload, attempt=attempt, source=source)
        with open(self.cfg["mentions_file"], "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def _run_wake(self, mid, payload):
        if not self.wake_cmd:
            # No wake command: an external hook reads mentions.jsonl and
            # reports back via `mark`. Lease expiry drives the retry.
            return
        try:
            proc = subprocess.run(
                self.wake_cmd, input=json.dumps(payload).encode(),
                capture_output=True,
                timeout=self.cfg["wake_timeout_seconds"])
            rc = proc.returncode
            tail = proc.stdout.decode(errors="replace").strip().splitlines()
            reason = tail[-1][:200] if tail else ""
        except subprocess.TimeoutExpired:
            rc, reason = -1, "wake timeout"
        except Exception as exc:
            rc, reason = -1, f"wake error {type(exc).__name__}"
        if self.cfg["wake_async"] and rc == 0:
            log(f"wake started (async) message_id={mid}; awaiting mark")
            return  # stays claimed until mark or lease expiry
        if rc == 0:
            self.store.finish(mid, "done", reason)
        elif rc == 2:
            self.store.finish(mid, "no_reply", reason)
        else:
            state = self.store.schedule_retry(
                mid, reason or f"wake exit {rc}",
                self.cfg["max_attempts"], self.cfg["retry_base_seconds"])
            log(f"message_id={mid} wake rc={rc} -> {state}")
        self.flush_acks()

    # --- retry sweeper ---------------------------------------------
    def sweep(self):
        for row in self.store.due_retries():
            payload = json.loads(row["payload"])
            self.ingest(payload, seq=None, source="retry")

    # --- Discord REST fallback (5s) --------------------------------
    def fallback_loop(self):
        """If the phone/relay path dies, still notice mentions within
        ~5s. Same dedup table, so double delivery is harmless."""
        fb = self.cfg.get("discord_fallback") or {}
        token = os.environ.get(fb.get("token_env", "DISCORD_BOT_TOKEN"), "")
        bot_id = str(fb.get("bot_id", ""))
        role_id = str(fb.get("group_role_id", ""))
        channels = [str(c) for c in fb.get("channels", [])]
        if not (token and bot_id and channels):
            return
        interval = self.cfg["fallback_poll_seconds"]
        last_seen = {}
        log(f"discord fallback on channels={len(channels)} every {interval}s")
        while True:
            for channel in channels:
                try:
                    req = urllib.request.Request(
                        f"https://discord.com/api/v10/channels/{channel}"
                        f"/messages?limit=10",
                        headers={"Authorization": f"Bot {token}",
                                 "User-Agent":
                                     "DiscordBot (discord-ai-presence, 1.0)"})
                    with urllib.request.urlopen(req, timeout=15) as r:
                        msgs = json.loads(r.read())
                except Exception as exc:
                    log(f"fallback poll failed {type(exc).__name__}")
                    continue
                for m in reversed(msgs or []):
                    mid = str(m.get("id", ""))
                    if not mid.isdigit():
                        continue
                    if channel not in last_seen:
                        last_seen[channel] = mid  # baseline: no replay
                        continue
                    if int(mid) <= int(last_seen[channel]):
                        continue
                    last_seen[channel] = mid
                    author = str((m.get("author") or {}).get("id", ""))
                    mentioned = any(str(u.get("id")) == bot_id
                                    for u in m.get("mentions") or [])
                    role_hit = role_id and role_id in [
                        str(x) for x in m.get("mention_roles") or []]
                    if author != bot_id and (mentioned or role_hit):
                        self.ingest(
                            {"message_id": mid, "channel": channel,
                             "from_user": author,
                             "mention_type": "direct" if mentioned else "role"},
                            source="fallback")
            time.sleep(interval)

    # --- main loop ---------------------------------------------------
    def run(self):
        log(f"start hybrid consumer identity={self.identity or '(main)'} "
            f"lease={self.cfg['lease_seconds']}s "
            f"max_attempts={self.cfg['max_attempts']}")
        threading.Thread(target=self.fallback_loop, daemon=True).start()
        backoff = 1
        last_sweep = 0.0
        while True:
            try:
                items = self.poll_once()
                backoff = 1
                for item in items:
                    payload = dict(item.get("arguments") or {},
                                   tool=item.get("tool"))
                    self.ingest(payload, seq=item.get("_seq"))
            except Exception as exc:
                log(f"poll failed {type(exc).__name__}; retry in {backoff}s")
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)
            if time.time() - last_sweep >= 5:
                last_sweep = time.time()
                self.sweep()
                self.flush_acks()


def selftest():
    import tempfile
    tmp = tempfile.mkdtemp(prefix="hybrid-selftest-")
    cfg = {"relay_host": "https://example.invalid",
           "endpoint_secret": "x", "relay_key": "y", "identity": "t",
           "mentions_file": os.path.join(tmp, "mentions.jsonl"),
           "state_db": os.path.join(tmp, "state.db"),
           "lease_seconds": 1, "max_attempts": 2,
           "retry_base_seconds": 0, "wake_timeout_seconds": 10,
           "wake_async": False, "fallback_poll_seconds": 5,
           "wake_command": [sys.executable, "-c",
                            "import sys,json; d=json.load(sys.stdin); "
                            "sys.exit(0 if d['message_id']!='2' else 3)"]}
    h = Hybrid(cfg)
    acked = []
    h.ack = lambda seqs: acked.extend(seqs) or len(seqs)

    # 1: wakes, exits 0 -> done, acked only after completion.
    assert h.ingest({"message_id": "1", "channel": "9"}, seq=10) == "wake"
    # duplicate while claimed: no second wake.
    assert h.ingest({"message_id": "1", "channel": "9"}, seq=11) in (
        "wait", "terminal")
    for _ in range(50):
        if h.store.get("1")["state"] == "done":
            break
        time.sleep(0.1)
    assert h.store.get("1")["state"] == "done", h.store.get("1")["state"]
    h.flush_acks()
    assert set(acked) >= {10}, acked
    # duplicate after done: terminal, its seq gets acked, no re-wake.
    assert h.ingest({"message_id": "1", "channel": "9"}, seq=12) == "terminal"
    h.flush_acks()
    assert 12 in acked, acked

    # 2: wake keeps failing -> retry_wait -> retry -> dead + ack.
    assert h.ingest({"message_id": "2", "channel": "9"}, seq=20) == "wake"
    for _ in range(50):
        if h.store.get("2")["state"] == "retry_wait":
            break
        time.sleep(0.1)
    assert h.store.get("2")["state"] == "retry_wait"
    assert 20 not in acked  # not acked before terminal state
    h.sweep()  # retry due (base 0) -> attempt 2 -> fails -> dead
    for _ in range(50):
        if h.store.get("2")["state"] == "dead":
            break
        time.sleep(0.1)
    assert h.store.get("2")["state"] == "dead"
    h.flush_acks()
    assert 20 in acked, acked

    # 3: async mark path.
    h.cfg["wake_command"] = []
    assert h.ingest({"message_id": "3", "channel": "9"}, seq=30) == "wake"
    h.store.finish("3", "no_reply", "not addressed to me")
    h.flush_acks()
    assert 30 in acked, acked
    print("selftest ok", h.store.counts())


def main(argv):
    if len(argv) > 1 and argv[1] == "--selftest":
        selftest()
        return
    cfg = load_cfg()
    if len(argv) > 1 and argv[1] == "mark":
        # mark <message_id> done|no-reply [reason...]
        mid, state = argv[2], argv[3].replace("-", "_")
        assert state in ("done", "no_reply"), state
        Store(cfg["state_db"]).finish(mid, state, " ".join(argv[4:]))
        print(f"marked {mid} {state}")
        return
    if len(argv) > 1 and argv[1] == "status":
        print(json.dumps(Store(cfg["state_db"]).counts()))
        return
    Hybrid(cfg).run()


if __name__ == "__main__":
    main(sys.argv)
