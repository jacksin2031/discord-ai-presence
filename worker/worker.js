// Mention relay fixed entry (Cloudflare Worker).
//
// Phone receivers POST HMAC-signed MCP-style notify_mention /
// notify_slack_mention here; agent-side consumers long-poll /poll and
// POST /ack after durably writing each item. The queue lives in a
// Durable Object. Notification only: no commands are executed.
//
// Why a fixed entry: free tunnels change hostname on every reconnect,
// which breaks receivers. A workers.dev subdomain never changes and
// the free tier (100k requests/day) is far above what long-polling
// uses (~9k/day per consumer at a 10s wait).
//
// Secrets (wrangler secret put / dashboard vars, never in code):
//   ENDPOINT_SECRET  random path segment for /mcp, /poll, /ack
//   RELAY_KEY        HMAC key shared with receivers + main consumer
//   CONSUMERS        optional JSON: {"<identity>": {"secret": "...",
//                    "key": "..."}} — identity-scoped poll/ack routes
//                    so a consumer can only see/ack its own events
//                    without holding the shared secret/key.
async function hmacHex(key, msg) {
  const k = await crypto.subtle.importKey(
    "raw", new TextEncoder().encode(key),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const sig = await crypto.subtle.sign("HMAC", k, new TextEncoder().encode(msg));
  return [...new Uint8Array(sig)].map(b => b.toString(16).padStart(2, "0")).join("");
}
function timingSafeEqual(a, b) {
  if (a.length !== b.length) return false;
  let r = 0;
  for (let i = 0; i < a.length; i++) r |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return r === 0;
}
async function verify(request, env, raw, key) {
  const ts = request.headers.get("X-Relay-Timestamp") || "";
  const sig = request.headers.get("X-Relay-Signature") || "";
  if (!ts || Math.abs(Date.now() / 1000 - Number(ts)) > 300) return false;
  const expect = await hmacHex(key || env.RELAY_KEY, ts + "." + raw);
  return timingSafeEqual(expect, sig);
}
const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), { status, headers: { "Content-Type": "application/json" } });

export class RelayQueue {
  constructor(ctx) { this.ctx = ctx; this.waiters = []; }
  async fetch(request) {
    const url = new URL(request.url);
    if (url.pathname === "/enqueue" && request.method === "POST") {
      const item = await request.json();
      const seq = (await this.ctx.storage.get("seq")) || 0;
      await this.ctx.storage.put("seq", seq + 1);
      await this.ctx.storage.put("q:" + String(seq).padStart(12, "0"), item);
      const waiters = this.waiters.splice(0);
      for (const w of waiters) w();
      return json({ ok: true, queued: seq });
    }
    if (url.pathname === "/poll" && request.method === "GET") {
      const waitMs = Math.min(Number(url.searchParams.get("wait") || 0), 25000);
      const identity = url.searchParams.get("identity") || "";
      let items = await this.peek(identity);
      if (!items.length && waitMs > 0) {
        await new Promise(resolve => {
          const t = setTimeout(resolve, waitMs);
          this.waiters.push(() => { clearTimeout(t); resolve(); });
        });
        items = await this.peek(identity);
      }
      return json({ ok: true, items });
    }
    if (url.pathname === "/ack" && request.method === "POST") {
      // Consumers confirm items are durably written before we delete
      // them. /poll only peeks: unacked items stay queued and are
      // redelivered on the next poll, and consumers dedup by
      // message_id, so redelivery is safe. (Drain-then-disconnect
      // loses events; peek + ack does not.)
      const body = await request.json().catch(() => ({}));
      const seqs = Array.isArray(body.seqs) ? body.seqs : [];
      const identity = url.searchParams.get("identity") || "";
      let keys = seqs
        .filter(s => Number.isInteger(s) && s >= 0)
        .map(s => "q:" + String(s).padStart(12, "0"));
      if (identity) {
        // Identity-scoped ack: only delete that identity's items.
        const kept = [];
        for (const k of keys) {
          const item = await this.ctx.storage.get(k);
          if (item && (item.arguments || {}).identity === identity) kept.push(k);
        }
        keys = kept;
      }
      if (keys.length) await this.ctx.storage.delete(keys);
      return json({ ok: true, acked: keys.length });
    }
    return json({ error: "not found" }, 404);
  }
  async peek(identity) {
    const map = await this.ctx.storage.list({ prefix: "q:", limit: 100 });
    if (!map.size) return [];
    return [...map.entries()]
      .filter(([, item]) => !identity || (item.arguments || {}).identity === identity)
      .map(([key, item]) => ({ ...item, _seq: Number(key.slice(2)) }));
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/healthz") return json({ ok: true });
    const stub = env.RELAY_QUEUE.get(env.RELAY_QUEUE.idFromName("main"));

    // Ingest: receivers POST signed MCP tools/call here.
    if (request.method === "POST" && url.pathname === "/mcp/" + env.ENDPOINT_SECRET) {
      const raw = await request.text();
      if (raw.length > 65536 || !(await verify(request, env, raw)))
        return json({ error: "forbidden" }, 403);
      let req;
      try { req = JSON.parse(raw); } catch { return json({ error: "bad json" }, 400); }
      const method = req.method || "", rid = req.id;
      if (rid === undefined || rid === null) return new Response(null, { status: 202 });
      let result;
      if (method === "initialize") {
        result = { protocolVersion: (req.params || {}).protocolVersion || "2025-03-26",
          capabilities: { tools: { listChanged: false } },
          serverInfo: { name: "mention-relay-worker", version: "1.0.0" } };
      } else if (method === "ping") {
        result = {};
      } else if (method === "tools/call") {
        const name = (req.params || {}).name;
        if (name !== "notify_mention" && name !== "notify_slack_mention")
          return json({ jsonrpc: "2.0", id: rid,
            result: { content: [{ type: "text", text: "unknown tool" }], isError: true } });
        await stub.fetch("https://queue/enqueue", { method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ tool: name,
            arguments: (req.params || {}).arguments || {},
            worker_received_at: new Date().toISOString() }) });
        const data = { ok: true, queued: true };
        result = { content: [{ type: "text", text: JSON.stringify(data) }],
          structuredContent: data, isError: false };
      } else {
        result = { content: [{ type: "text", text: "method not found" }], isError: true };
      }
      return json({ jsonrpc: "2.0", id: rid, result });
    }

    // Main consumer: long-poll + ack with the shared secret/key.
    if (request.method === "GET" && url.pathname === "/poll/" + env.ENDPOINT_SECRET) {
      if (!(await verify(request, env, ""))) return json({ error: "forbidden" }, 403);
      const wait = url.searchParams.get("wait") || "0";
      return stub.fetch("https://queue/poll?wait=" + encodeURIComponent(wait));
    }
    if (request.method === "POST" && url.pathname === "/ack/" + env.ENDPOINT_SECRET) {
      const raw = await request.text();
      if (raw.length > 65536 || !(await verify(request, env, raw)))
        return json({ error: "forbidden" }, 403);
      return stub.fetch("https://queue/ack", { method: "POST",
        headers: { "Content-Type": "application/json" }, body: raw });
    }

    // Identity-scoped consumers: /poll/<identity>/<secret> and
    // /ack/<identity>/<secret>, each with its own key from CONSUMERS.
    let consumers = {};
    try { consumers = JSON.parse(env.CONSUMERS || "{}"); } catch { consumers = {}; }
    for (const [identity, cred] of Object.entries(consumers)) {
      if (!cred || !cred.secret || !cred.key) continue;
      if (request.method === "GET" &&
          url.pathname === `/poll/${identity}/${cred.secret}`) {
        if (!(await verify(request, env, "", cred.key)))
          return json({ error: "forbidden" }, 403);
        const wait = url.searchParams.get("wait") || "0";
        return stub.fetch(`https://queue/poll?identity=${encodeURIComponent(identity)}` +
          "&wait=" + encodeURIComponent(wait));
      }
      if (request.method === "POST" &&
          url.pathname === `/ack/${identity}/${cred.secret}`) {
        const raw = await request.text();
        if (raw.length > 65536 || !(await verify(request, env, raw, cred.key)))
          return json({ error: "forbidden" }, 403);
        return stub.fetch(`https://queue/ack?identity=${encodeURIComponent(identity)}`,
          { method: "POST", headers: { "Content-Type": "application/json" }, body: raw });
      }
    }
    return json({ error: "not found" }, 404);
  }
};
