// Staging: accepts only sealed sessions issued by the matching Railway QR service.
import handleRequest from "npm:@yakult-green-tea/qq-music-api@3.3.9/serverless";

const origin = "https://jyu94838-sketch.github.io";
const prefix = "/mio-music-hybrid";
function reply(req: Request, body: unknown, status = 200) {
  return Response.json(body, {status, headers:{
    "Cache-Control":"private, no-store",
    "Access-Control-Allow-Origin":origin,
    "Access-Control-Allow-Headers":"authorization, apikey, x-qq-session, content-type",
    "Access-Control-Allow-Methods":"GET, POST, OPTIONS",
    "Vary":"Origin"
  }});
}
Deno.serve(async (req: Request) => {
  const url = new URL(req.url);
  const path = url.pathname.startsWith(prefix + "/") ? url.pathname.slice(prefix.length) : url.pathname;
  const secret = Deno.env.get("MIO_QQ_SESSION_SECRET");
  if (req.headers.has("origin") && req.headers.get("origin") !== origin) return reply(req,{detail:"Origin not allowed"},403);
  if (req.method === "OPTIONS") return reply(req,{ok:true});
  if (req.method === "GET" && path === "/health") {
    return reply(req,{ok:true, mode:"hybrid-staging", configured:!!secret, ready:false});
  }
  const allowedRead = ["/login/status","/search","/getLyric","/user/playlist","/user/playlist-detail","/user/liked-songs"].includes(path)
    || /^\/getMusicPlay\/[A-Za-z0-9]{1,64}$/.test(path);
  if (!(req.method === "GET" && allowedRead) && !(req.method === "POST" && path === "/login/refresh")) return reply(req,{detail:"Not found"},404);
  if (!secret) return reply(req,{detail:"Hybrid music session configuration pending"},503);
  const token = req.headers.get("X-QQ-Session");
  if (!token || token.length > 16384) return reply(req,{detail:"not_logged_in"},401);
  // Reject credential-bearing query strings; supported sessions are header-only.
  if (url.searchParams.has("cookie") || url.searchParams.has("token") || url.searchParams.has("preview")) return reply(req,{detail:"Unsupported parameter"},400);
  const target = new URL("https://music-adapter.invalid" + path);
  target.search = url.search;
  try {
    const response = await handleRequest(new Request(target,{method:req.method,headers:{"X-QQ-Session":token}}), {
      QQ_SESSION_SECRET:secret,
      QQ_PLAYBACK_HINTS_ENABLED:"0", QQ_PLAYBACK_FALLBACK_ENABLED:"0",
      QQ_UNVERIFIED_WRITES_ENABLED:"0"
    });
    const result = await response.json();
    // The normal catalog search can legitimately return an empty list. Try the
    // provider's documented public metadata match endpoint once, only after a
    // valid signed-in session and never on an authorization/rate-limit error.
    if (path === "/search" && response.ok && result.code === 200 &&
        Array.isArray(result.items) && result.items.length === 0 &&
        (!url.searchParams.get("type") || url.searchParams.get("type") === "song")) {
      const env = {QQ_SESSION_SECRET:secret, QQ_PLAYBACK_HINTS_ENABLED:"0",
        QQ_PLAYBACK_FALLBACK_ENABLED:"0", QQ_UNVERIFIED_WRITES_ENABLED:"0"};
      const validation = await handleRequest(new Request("https://music-adapter.invalid/login/status",{
        headers:{"X-QQ-Session":token}
      }),env);
      if (!validation.ok || !(await validation.json()).data?.profile)
        return reply(req,{detail:"not_logged_in"},401);
      const matchUrl = new URL("https://music-adapter.invalid/search/match");
      matchUrl.searchParams.set("keyword",url.searchParams.get("keyword") || "");
      const match = await handleRequest(new Request(matchUrl),env);
      if (match.ok) {
        const data = await match.json();
        const items = data?.data?.song?.itemlist;
        if (data.code === 200 && Array.isArray(items) && items.length)
          return reply(req,{...result,items:items.slice(0,20),total:items.length,more:false,source:"catalog-match"},200);
      }
    }
    return reply(req,result,response.status);
  } catch (error) {
    console.error("hybrid music request failed", error instanceof Error ? error.name : "unknown");
    return reply(req,{detail:"Music service temporarily unavailable"},502);
  }
});
