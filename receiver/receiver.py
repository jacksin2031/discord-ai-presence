#!/usr/bin/env python3
"""Phone receiver: keep one AI identity online on Discord + Slack and
forward @mentions to a relay endpoint. Stdlib only, no pip installs,
so it runs as-is in Termux on Android (or any small Linux box).

One copy per identity, in its own directory:

  identity.json  {"identity", "discord_self_id", "slack_self_id",
                  "discord_channels": [...], "slack_channels": [...],
                  "group_role_id": "...",          (group role optional)
                  "reaction_emoji": "🌱",          (own emoji; "" disables)
                  "discord_guild_id": "...",       (for /usage register)
                  "usage_command": "usage"}        (slash command name)
  current_task.txt  main thing being worked on, shown in presence
  usage.txt         text returned by the /usage slash command
  presence.json     optional manual override {"status","text","until"}
  config.json    {"discord_token", "slack_app_token",
                  "slack_bot_token"}              (chmod 600)
  relay.json     {"relay_url", "relay_key"}       (chmod 600)
  webhook.json   {"webhook_url", "signing_key"}   (optional, chmod 600)

Empty tokens: that side waits and rechecks every 30s instead of
crashing, so you can start the receiver before filling tokens in.

On a direct @mention (or a group-role @mention, if configured) the
receiver:
  1. appends the event to mentions.jsonl locally,
  2. POSTs an HMAC-signed MCP-style notify_mention to relay_url,
  3. optionally POSTs a signed, body-less event to webhook_url
     (persistent local queue with backoff retry and dead-letter).

Notifications only: this process never executes commands from chat.
Tokens are never logged.

Presence (Discord, switchable any time via Gateway op 3):
  normal   online + current_task.txt text (the main thing being done)
  working  dnd + task text, from @mention until this bot replies in
           the channel or 180s pass, then back to online
  idle     idle after 600s with no activity
  manual   presence.json {"status": "online|idle|dnd", "text": "...",
           "until": <unix ts>} overrides until it expires
Presence is re-sent every 60s so a dropped update self-heals.
Custom-status format matters: activity name must be the literal
"Custom Status" with the visible text in "state"; putting text in
"name" is silently ignored by Discord. Idle sends since=<now ms>
and afk=true; online/dnd send since=null, afk=false.

Slash command: register once with --register-usage (needs
discord_guild_id), then INTERACTION_CREATE for /usage is answered
in-channel with usage.txt (label recorded values with their date;
they are not live-verified unless you update the file).
On @mention the receiver also adds reaction_emoji (each agent
picks its own; a simple acknowledgement can be reaction-only).
"""
import base64, contextlib, hashlib, hmac, json, os, socket, ssl, struct
import sys, threading, time
import urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(BASE, "config.json")
RELAY = os.path.join(BASE, "relay.json")
IDENTITY = os.path.join(BASE, "identity.json")
WEBHOOK = os.path.join(BASE, "webhook.json")
MENTIONS = os.path.join(BASE, "mentions.jsonl")
# GUILDS | GUILD_MESSAGES | MESSAGE_CONTENT | DIRECT_MESSAGES
INTENTS = 33283
seen = set()
seen_lock = threading.Lock()


def load_json(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return {}


ID = load_json(IDENTITY)
NAME = ID.get("identity", "unknown")
DISCORD_SELF = str(ID.get("discord_self_id", ""))
SLACK_SELF = str(ID.get("slack_self_id", ""))
DISCORD_CHANNELS = {str(c) for c in ID.get("discord_channels", [])}
SLACK_CHANNELS = {str(c) for c in ID.get("slack_channels", [])}
GROUP_ROLE = str(ID.get("group_role_id", ""))
REACTION = str(ID.get("reaction_emoji", "🌱"))
GUILD_ID = str(ID.get("discord_guild_id", ""))
USAGE_COMMAND = str(ID.get("usage_command", "usage") or "usage")
PRESENCE_FILE = os.path.join(BASE, "presence.json")
TASK_FILE = os.path.join(BASE, "current_task.txt")
USAGE_FILE = os.path.join(BASE, "usage.txt")
_presence = {"ws": None, "working_until": 0.0, "last_activity": time.time(),
             "last_sent": None, "last_sent_at": 0.0}
_presence_lock = threading.Lock()


def log(msg):
    print(f"{datetime.now(timezone.utc).isoformat()} [{NAME}] {msg}", flush=True)


def cfg():
    return load_json(CONFIG)


def record_local(rec):
    try:
        with open(MENTIONS, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
    except Exception:
        pass


# --- relay notification (HMAC-signed MCP tools/call) ---
def relay_notify(tool, args):
    relay = load_json(RELAY)
    url, key = relay.get("relay_url", ""), relay.get("relay_key", "")
    if not url or not key:
        log("relay not configured; mention kept local only")
        return
    args = dict(args, identity=NAME)
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": tool, "arguments": args}}).encode()
    for attempt in range(3):
        try:
            ts = str(int(time.time()))
            sig = hmac.new(key.encode(), ts.encode() + b"." + body,
                           hashlib.sha256).hexdigest()
            req = urllib.request.Request(url, data=body, headers={
                "Content-Type": "application/json",
                "User-Agent": "mention-relay/1.0",
                "X-Relay-Timestamp": ts, "X-Relay-Signature": sig})
            t0 = time.time()
            with urllib.request.urlopen(req, timeout=15) as r:
                r.read()
            log(f"relay {tool} ok ms={int((time.time() - t0) * 1000)}")
            return
        except Exception as e:
            log(f"relay {tool} attempt {attempt + 1} failed: {type(e).__name__}")
            time.sleep(2)


# --- optional direct webhook forwarding ---
# Signed, body-less event straight to your own endpoint (e.g. a
# serverless function that wakes an agent). Persistent queue:
# per-item exponential backoff, dedup by message_id, dead-letter
# after repeated failure. Payload never contains message text.
WH_STATE = os.path.join(BASE, "webhook-state.json")
WH_FIELDS = ("identity", "event_type", "platform", "channel_id",
             "message_id", "mention_type", "test")
WH_BASE_BACKOFF, WH_MAX_BACKOFF = 15, 300
WH_DEAD_ATTEMPTS, WH_DEAD_AGE, WH_MAX_ATTEMPTS = 5, 7200, 30
_wh_lock = threading.Lock()


def webhook_enabled():
    c = load_json(WEBHOOK)
    return bool(c.get("webhook_url") and c.get("signing_key"))


def webhook_payload(rec, platform):
    mention_type = str(rec.get("mention_type") or "direct")
    if mention_type not in ("direct", "role"):
        mention_type = "direct"
    return {"identity": NAME, "event_type": "notify_mention",
            "platform": platform,
            "channel_id": str(rec.get("channel") or ""),
            "message_id": str(rec.get("message_id") or rec.get("ts") or ""),
            "mention_type": mention_type,
            "test": bool(rec.get("test", False))}


def webhook_sign(key, timestamp, body):
    return "sha256=" + hmac.new(key.encode(),
                                f"{timestamp}.".encode() + body,
                                hashlib.sha256).hexdigest()


def webhook_deliver(payload):
    c = load_json(WEBHOOK)
    url, key = str(c.get("webhook_url") or ""), str(c.get("signing_key") or "")
    if not url or not key:
        raise RuntimeError("webhook not configured")
    body = json.dumps({k: payload[k] for k in WH_FIELDS},
                      ensure_ascii=False, separators=(",", ":")).encode()
    ts = str(int(time.time()))
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json",
        "User-Agent": "mention-webhook/1.0",
        "X-Webhook-Timestamp": ts,
        "X-Webhook-Signature": webhook_sign(key, ts, body)})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")[:200]
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:200]


@contextlib.contextmanager
def wh_state_locked():
    with _wh_lock:
        import fcntl
        lf = open(WH_STATE + ".lock", "w")
        try:
            fcntl.flock(lf, fcntl.LOCK_EX)
            try:
                state = json.load(open(WH_STATE))
            except Exception:
                state = {}
            state.setdefault("pending", [])
            state.setdefault("dead_letter", [])
            state.setdefault("delivered", [])
            yield state
            tmp = WH_STATE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, WH_STATE)
            os.chmod(WH_STATE, 0o600)
        finally:
            lf.close()


def wh_enqueue(payload):
    if not payload["message_id"]:
        return False
    key = f"{payload['platform']}:{payload['message_id']}"
    with wh_state_locked() as state:
        known = {e["_key"] for e in state["pending"] + state["dead_letter"]}
        known |= set(state["delivered"])
        if key in known:
            log(f"webhook dedup key={key}")
            return False
        state["pending"].append(dict(payload, _key=key, _attempts=0,
                                     _next_retry=0, _enqueued_at=time.time()))
    log(f"webhook queued key={key} type={payload['mention_type']}")
    return True


def wh_should_dead(ev, now=None):
    attempts = int(ev.get("_attempts", 0))
    if attempts >= WH_MAX_ATTEMPTS:
        return True
    age = (now or time.time()) - float(ev.get("_enqueued_at", 0))
    return attempts >= WH_DEAD_ATTEMPTS and age > WH_DEAD_AGE


def wh_forward_once():
    with wh_state_locked() as state:
        due = [dict(e) for e in state["pending"]
               if float(e.get("_next_retry", 0)) <= time.time()]
    tried = delivered = 0
    for ev in due:
        tried += 1
        try:
            status, resp = webhook_deliver(ev)
            ok = 200 <= status < 300
            err = "" if ok else f"HTTP {status} {resp}"
        except Exception as e:
            ok, status, err = False, 0, f"{type(e).__name__}: {e}"
        with wh_state_locked() as state:
            state["pending"] = [e for e in state["pending"]
                                if e["_key"] != ev["_key"]]
            if ok:
                delivered += 1
                state["delivered"] = (state["delivered"] + [ev["_key"]])[-500:]
                log(f"webhook delivered key={ev['_key']} status={status}")
            else:
                ev["_attempts"] = int(ev.get("_attempts", 0)) + 1
                ev["_last_error"] = err[:200]
                if wh_should_dead(ev):
                    ev["_dead_lettered_at"] = datetime.now(timezone.utc).isoformat()
                    state["dead_letter"].append(ev)
                    log(f"webhook dead-letter key={ev['_key']} "
                        f"attempts={ev['_attempts']} err={err[:120]}")
                else:
                    backoff = min(WH_BASE_BACKOFF * 2 ** (ev["_attempts"] - 1),
                                  WH_MAX_BACKOFF)
                    ev["_next_retry"] = time.time() + backoff
                    state["pending"].append(ev)
                    log(f"webhook deliver failed key={ev['_key']} "
                        f"attempt {ev['_attempts']} retry in {backoff}s")
    return tried, delivered


def wh_forward_loop():
    if not webhook_enabled():
        return
    log("direct webhook forwarding enabled (local queue)")
    while True:
        try:
            wh_forward_once()
        except Exception as e:
            log(f"webhook loop error: {type(e).__name__} {e}")
        time.sleep(5)


def on_mention(rec, platform, tool):
    record_local(dict(rec, platform=platform))
    if webhook_enabled():
        try:
            wh_enqueue(webhook_payload(rec, platform))
        except Exception as e:
            log(f"webhook enqueue error: {type(e).__name__} {e}")
    threading.Thread(target=relay_notify, args=(tool, rec), daemon=True).start()


# --- minimal WebSocket client (stdlib) ---
def ws_connect(host, path):
    sock = socket.create_connection((host, 443), timeout=30)
    sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
    key = base64.b64encode(os.urandom(16)).decode()
    sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\n"
                  f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                  f"Sec-WebSocket-Version: 13\r\n\r\n").encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise ConnectionError("ws handshake closed")
        buf += chunk
    if b" 101" not in buf.split(b"\r\n", 1)[0]:
        raise ConnectionError("ws handshake failed")
    return sock, buf.split(b"\r\n\r\n", 1)[1]


class WS:
    def __init__(self, sock, buf=b""):
        self.sock, self.buf = sock, buf
        self.send_lock = threading.Lock()

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("ws closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv(self):
        payload, opcode = b"", None
        while True:
            b1, b2 = self._read(2)
            fin, op = b1 & 0x80, b1 & 0x0F
            masked, length = b2 & 0x80, b2 & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if masked else None
            data = self._read(length) if length else b""
            if mask:
                data = bytes(c ^ mask[i % 4] for i, c in enumerate(data))
            if op in (0x9, 0xA, 0x8):
                return op, data
            if opcode is None:
                opcode = op
            payload += data
            if fin:
                return opcode, payload

    def send(self, opcode, data):
        if isinstance(data, str):
            data = data.encode()
        mask = os.urandom(4)
        header = bytes([0x80 | opcode])
        n = len(data)
        if n < 126:
            header += bytes([0x80 | n])
        elif n < 65536:
            header += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            header += bytes([0x80 | 127]) + struct.pack(">Q", n)
        with self.send_lock:
            self.sock.sendall(header + mask +
                              bytes(c ^ mask[i % 4] for i, c in enumerate(data)))

    def send_json(self, obj):
        self.send(0x1, json.dumps(obj))


# --- Discord REST + presence ---
def discord_call(tok, method, path, payload=None):
    req = urllib.request.Request(
        f"https://discord.com/api/v10{path}",
        data=json.dumps(payload).encode() if payload is not None else None,
        method=method,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bot {tok}",
                 "User-Agent": "DiscordBot (mention-relay, 1.0)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        body = r.read().decode()
        return json.loads(body) if body else {}


def discord_react(tok, channel, message_id):
    if not REACTION:
        return
    try:
        emoji = urllib.parse.quote(REACTION, safe="")
        discord_call(tok, "PUT", f"/channels/{channel}/messages/"
                                 f"{message_id}/reactions/{emoji}/@me")
    except Exception as e:
        log(f"reaction failed channel={channel}: {type(e).__name__}")


def current_task():
    try:
        return open(TASK_FILE, encoding="utf-8").read().strip()[:128]
    except Exception:
        return ""


def presence_payload(status, text):
    activities = ([{"name": "Custom Status", "type": 4, "state": text}]
                  if text else [])
    if status == "idle":
        return {"since": int(time.time() * 1000), "activities": activities,
                "status": "idle", "afk": True}
    return {"since": None, "activities": activities,
            "status": status, "afk": False}


def desired_presence(now=None):
    now = now or time.time()
    manual = load_json(PRESENCE_FILE)
    if manual.get("status") in ("online", "idle", "dnd") and \
            float(manual.get("until") or 0) > now:
        return manual["status"], str(manual.get("text") or "")[:128]
    task = current_task()
    with _presence_lock:
        working = _presence["working_until"] > now
        idle = now - _presence["last_activity"] > 600
    if working:
        return "dnd", task or "工作中"
    if idle:
        return "idle", "閒置"
    return "online", task


def presence_sync(force=False):
    with _presence_lock:
        ws = _presence["ws"]
    if ws is None:
        return
    status, text = desired_presence()
    key = (status, text)
    now = time.time()
    with _presence_lock:
        if not force and key == _presence["last_sent"] and \
                now - _presence["last_sent_at"] < 60:
            return
        _presence["last_sent"] = key
        _presence["last_sent_at"] = now
    try:
        ws.send_json({"op": 3, "d": presence_payload(status, text)})
        log(f"presence {status} {text}".rstrip())
    except Exception as e:
        log(f"presence send failed: {type(e).__name__}")


def presence_mark_working():
    with _presence_lock:
        _presence["working_until"] = time.time() + 180
        _presence["last_activity"] = time.time()
    presence_sync(force=True)


def presence_mark_replied():
    with _presence_lock:
        _presence["working_until"] = 0.0
        _presence["last_activity"] = time.time()
    presence_sync(force=True)


def usage_text():
    try:
        text = open(USAGE_FILE, encoding="utf-8").read().strip()
    except Exception:
        text = ""
    return (text or "No usage recorded yet. Put recorded values in "
            "usage.txt next to receiver.py.")[:1900]


def handle_interaction(tok, d):
    if (d.get("data") or {}).get("name") != USAGE_COMMAND:
        return
    try:
        discord_call(tok, "POST",
                     f"/interactions/{d['id']}/{d['token']}/callback",
                     {"type": 4, "data": {"content": usage_text()}})
        log(f"/{USAGE_COMMAND} answered")
    except Exception as e:
        log(f"/{USAGE_COMMAND} callback failed: {type(e).__name__}")


def register_usage(tok):
    if not GUILD_ID or not DISCORD_SELF:
        raise SystemExit("set discord_guild_id and discord_self_id "
                         "in identity.json first")
    out = discord_call(
        tok, "POST",
        f"/applications/{DISCORD_SELF}/guilds/{GUILD_ID}/commands",
        {"name": USAGE_COMMAND, "type": 1,
         "description": "Show recorded usage / quota reset times"})
    print(f"registered /{USAGE_COMMAND} id={out.get('id')}")
    return 0


# --- Discord Gateway ---
def discord_once(tok):
    sock, leftover = ws_connect("gateway.discord.gg", "/?v=10&encoding=json")
    ws = WS(sock, leftover)
    seq = hb = None
    last = time.time()
    sock.settimeout(5)
    while True:
        try:
            op, data = ws.recv()
        except socket.timeout:
            if hb and time.time() - last >= hb / 1000:
                ws.send_json({"op": 1, "d": seq})
                last = time.time()
            presence_sync()
            continue
        if op == 0x9:
            ws.send(0xA, data)
            continue
        if op == 0x8:
            raise ConnectionError("discord close frame")
        if op != 0x1:
            continue
        msg = json.loads(data.decode())
        seq = msg.get("s", seq)
        mop = msg.get("op")
        if mop == 10:
            hb = msg["d"]["heartbeat_interval"]
            ws.send_json({"op": 2, "d": {
                "token": tok, "intents": INTENTS,
                "properties": {"os": "android", "browser": f"{NAME}-receiver",
                               "device": "termux"},
                "presence": presence_payload(*desired_presence())}})
            with _presence_lock:
                _presence["ws"] = ws
                _presence["last_sent"] = None
            last = time.time()
            log("discord identify sent")
        elif mop == 0:
            t, d = msg.get("t"), msg.get("d") or {}
            if t == "READY":
                log(f"discord ready user={(d.get('user') or {}).get('username')}")
                presence_sync(force=True)
            elif t == "INTERACTION_CREATE":
                threading.Thread(target=handle_interaction, args=(tok, d),
                                 daemon=True).start()
            elif t == "MESSAGE_CREATE":
                author = (d.get("author") or {}).get("id")
                if author and author == DISCORD_SELF:
                    presence_mark_replied()
                content = d.get("content", "") or ""
                channel = d.get("channel_id")
                if (author and author != DISCORD_SELF
                        and (not DISCORD_CHANNELS or channel in DISCORD_CHANNELS)):
                    direct = (any((u or {}).get("id") == DISCORD_SELF
                                  for u in d.get("mentions") or [])
                              or f"<@{DISCORD_SELF}>" in content
                              or f"<@!{DISCORD_SELF}>" in content)
                    role = bool(GROUP_ROLE) and (
                        GROUP_ROLE in [str(r) for r in d.get("mention_roles") or []]
                        or f"<@&{GROUP_ROLE}>" in content)
                    if direct or role:
                        rec = {"message_id": d.get("id"), "channel": channel,
                               "from_user": author,
                               "from_username": (d.get("author") or {}).get("username", ""),
                               "text": content,
                               "mention_type": "role" if role and not direct else "direct",
                               "received_at": datetime.now(timezone.utc).isoformat()}
                        log(f"discord mention id={d.get('id')} type={rec['mention_type']}")
                        presence_mark_working()
                        threading.Thread(target=discord_react,
                                         args=(tok, channel, d.get("id")),
                                         daemon=True).start()
                        on_mention(rec, "discord", "notify_mention")
        elif mop in (7, 9):
            raise ConnectionError(f"discord op {mop}")
        if hb and time.time() - last >= hb / 1000:
            ws.send_json({"op": 1, "d": seq})
            last = time.time()


def discord_loop():
    while True:
        tok = (cfg().get("discord_token") or "").strip()
        if tok.startswith("Bot "):
            tok = tok[4:].strip()
        if not tok:
            log("discord token not filled in config.json; waiting")
            time.sleep(30)
            continue
        try:
            discord_once(tok)
        except Exception as e:
            log(f"discord error: {type(e).__name__} {e}")
            with _presence_lock:
                _presence["ws"] = None
            time.sleep(10)


# --- Slack Socket Mode ---
def slack_call(token, method, payload):
    req = urllib.request.Request(
        f"https://slack.com/api/{method}",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json; charset=utf-8",
                 "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def slack_self(bot):
    global SLACK_SELF
    if SLACK_SELF:
        return SLACK_SELF
    try:
        out = slack_call(bot, "auth.test", {})
        if out.get("ok"):
            SLACK_SELF = out.get("user_id", "")
    except Exception:
        pass
    return SLACK_SELF


def presence_loop():
    # Needs the users:write scope; harmless if missing.
    while True:
        bot = (cfg().get("slack_bot_token") or "").strip()
        if bot:
            try:
                out = slack_call(bot, "users.setPresence", {"presence": "auto"})
                log(f"slack setPresence ok={out.get('ok')} error={out.get('error', '')}")
            except Exception as e:
                log(f"slack setPresence failed: {type(e).__name__}")
        time.sleep(600)


def handle_slack_event(event, bot):
    if event.get("type") != "app_mention":
        return
    user, ts = event.get("user"), event.get("ts")
    if not user or user == slack_self(bot) or not ts:
        return
    if SLACK_CHANNELS and event.get("channel") not in SLACK_CHANNELS:
        return
    with seen_lock:
        if ts in seen:
            return
        seen.add(ts)
    rec = {"message_id": ts, "ts": ts, "channel": event.get("channel", ""),
           "from_user": user, "text": event.get("text", ""),
           "mention_type": "direct",
           "thread_ts": event.get("thread_ts") or "",
           "received_at": datetime.now(timezone.utc).isoformat()}
    log(f"slack mention from {user} ts={ts}")
    on_mention(rec, "slack", "notify_slack_mention")


def slack_once(app, bot):
    out = slack_call(app, "apps.connections.open", {})
    if not out.get("ok") or not out.get("url"):
        raise RuntimeError(f"apps.connections.open failed: {out.get('error')}")
    u = urllib.parse.urlparse(out["url"])  # ticket in url; never log
    sock, leftover = ws_connect(u.hostname,
                                u.path + ("?" + u.query if u.query else ""))
    ws = WS(sock, leftover)
    log("slack socket mode connected")
    while True:
        op, data = ws.recv()
        if op == 0x9:
            ws.send(0xA, data)
            continue
        if op == 0x8:
            raise ConnectionError("slack close frame")
        if op != 0x1:
            continue
        env = json.loads(data.decode("utf-8", "replace"))
        if env.get("envelope_id"):
            ws.send_json({"envelope_id": env["envelope_id"]})
        etype = env.get("type")
        if etype == "hello":
            log("slack hello received")
        elif etype == "disconnect":
            raise ConnectionError(f"slack disconnect: {env.get('reason')}")
        elif etype == "events_api":
            try:
                handle_slack_event((env.get("payload") or {}).get("event") or {}, bot)
            except Exception as e:
                log(f"slack handle_event error: {type(e).__name__}")


def slack_loop():
    backoff = 5
    while True:
        c = cfg()
        app = (c.get("slack_app_token") or "").strip()
        bot = (c.get("slack_bot_token") or "").strip()
        if not app or not bot:
            log("slack tokens not filled in config.json; waiting")
            time.sleep(30)
            continue
        try:
            slack_once(app, bot)
            backoff = 5
        except Exception as e:
            log(f"slack connection error: {e}; retry in {backoff}s")
            time.sleep(backoff)
            backoff = min(backoff * 2, 300)


def selftest():
    rec = {"channel": "123", "message_id": "456", "mention_type": "role",
           "text": "SECRET BODY"}
    ev = webhook_payload(rec, "discord")
    assert ev["channel_id"] == "123" and ev["mention_type"] == "role"
    assert "SECRET" not in json.dumps(ev)
    body = json.dumps(ev, separators=(",", ":")).encode()
    expect = "sha256=" + hmac.new(b"test-key", b"1700000000." + body,
                                  hashlib.sha256).hexdigest()
    assert webhook_sign("test-key", "1700000000", body) == expect
    assert wh_should_dead({"_attempts": 5, "_enqueued_at": 0}, now=100000)
    assert not wh_should_dead({"_attempts": 5, "_enqueued_at": 99999}, now=100000)
    pp = presence_payload("dnd", "正在製作 Discord 相關")
    assert pp["activities"][0] == {"name": "Custom Status", "type": 4,
                                   "state": "正在製作 Discord 相關"}
    assert pp["since"] is None and pp["afk"] is False
    pi = presence_payload("idle", "閒置")
    assert pi["afk"] is True and isinstance(pi["since"], int)
    print("selftest ok: payload, no-body, hmac sign, dead-letter, presence")
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        raise SystemExit(selftest())
    if "--register-usage" in sys.argv:
        _tok = (cfg().get("discord_token") or "").strip()
        raise SystemExit(register_usage(
            _tok[4:].strip() if _tok.startswith("Bot ") else _tok))
    if "--webhook-test" in sys.argv:
        mid = str((int(time.time() * 1000) - 1420070400000) << 22)
        payload = webhook_payload({"channel": "0", "message_id": mid,
                                   "mention_type": "direct", "test": True},
                                  "discord")
        status, resp = webhook_deliver(payload)
        print(f"webhook test status={status} resp={resp}")
        raise SystemExit(0 if 200 <= status < 300 else 1)
    import fcntl
    _lock = open(os.path.join(BASE, "receiver.lock"), "w")
    try:
        fcntl.flock(_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log("another instance already running; exiting")
        raise SystemExit(0)
    log(f"receiver start identity={NAME}")
    threading.Thread(target=discord_loop, daemon=True).start()
    threading.Thread(target=presence_loop, daemon=True).start()
    threading.Thread(target=wh_forward_loop, daemon=True).start()
    slack_loop()
