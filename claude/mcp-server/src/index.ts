/**
 * Entry point for Vercel. The server itself is in mcp.ts (deliberately not
 * named app.ts or server.ts, which Vercel would also treat as an entry point).
 *
 * 1. Logs one line per request (method, path, status, time, user agent).
 *    It never logs query strings, headers, bodies or tokens.
 * 2. Adds the Discord tools (discord.ts) and a /healthz.
 * 3. Drops form-action from the authorize page's CSP. Browsers apply
 *    form-action to the redirect that follows the form POST too, so it
 *    blocked the 302 back to Claude's callback and the page seemed to do
 *    nothing. The redirect target is already checked against an allow-list.
 */
import { Hono } from "hono";
import inner from "./mcp.js";
import { discordProblems, installDiscordTools } from "./discord.js";

installDiscordTools();

const app = new Hono();

app.use("*", async (c, next) => {
  const t0 = Date.now();
  await next();
  const csp = c.res.headers.get("Content-Security-Policy");
  if (csp && csp.includes("form-action")) {
    c.res.headers.set("Content-Security-Policy", csp.replace(/form-action[^;]*;\s*/, ""));
  }
  c.res.headers.set("X-Duet-Entry", "index-v4"); // lets us check which entry is live
  const ua = (c.req.header("user-agent") ?? "").slice(0, 80);
  console.log(
    JSON.stringify({ m: c.req.method, p: new URL(c.req.url).pathname, s: c.res.status, ms: Date.now() - t0, ua }),
  );
});

app.get("/healthz", async (c) => {
  const s = (await (await inner.request("/healthz")).json()) as { problems: string[] };
  const discord = discordProblems();
  return c.json({
    ok: s.problems.length === 0 && discord.length === 0,
    problems: s.problems,
    discord: { ok: discord.length === 0, problems: discord },
  });
});

app.route("/", inner);

export default app;
