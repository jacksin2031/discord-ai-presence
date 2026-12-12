// Minimal signed-webhook receiver for a ChatGPT-side agent
// (serverless function shape: export default { fetch }).
// The phone receiver POSTs body-less mention events signed with
// HMAC-SHA256: headers X-Webhook-Timestamp (unix seconds) and
// X-Webhook-Signature: sha256=<hex of HMAC(timestamp + "." + body)>.
// Verify, dedup by message_id, ack fast, then wake your agent.
// Secrets come from environment variables, never from the repo.

const seen = new Set(); // use durable storage in production

async function hmacHex(key, msg) {
  const enc = new TextEncoder();
  const k = await crypto.subtle.importKey(
    "raw", enc.encode(key), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const sig = await crypto.subtle.sign("HMAC", k, enc.encode(msg));
  return [...new Uint8Array(sig)].map(b => b.toString(16).padStart(2, "0")).join("");
}

export default {
  async fetch(req, env) {
    if (req.method !== "POST") return new Response("method", { status: 405 });
    const body = await req.text();
    const ts = req.headers.get("x-webhook-timestamp") || "";
    const sig = (req.headers.get("x-webhook-signature") || "").replace(/^sha256=/, "");
    if (!ts || Math.abs(Date.now() / 1000 - Number(ts)) > 90)
      return new Response("stale", { status: 401 });
    const expected = await hmacHex(env.WEBHOOK_SIGNING_KEY, `${ts}.${body}`);
    if (sig !== expected) return new Response("bad signature", { status: 401 });

    const event = JSON.parse(body);
    if (event.test) return Response.json({ ok: true, state: "test_only", posted: false });
    if (seen.has(event.message_id)) return Response.json({ ok: true, duplicate: true });
    seen.add(event.message_id);

    // TODO: wake your agent with {identity, platform, channel_id,
    // message_id, mention_type}; fetch message context with your
    // Discord/Slack bot token; reply @-mentioning the sender.
    // Return 503 while your agent side is disabled: the receiver
    // queues and retries with backoff, so nothing is lost.
    return Response.json({ ok: true, queued: true });
  },
};
