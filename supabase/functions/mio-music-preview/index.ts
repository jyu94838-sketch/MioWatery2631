// Isolated compatibility probe. No account credentials or playback access.
import handleRequest from "npm:@yakult-green-tea/qq-music-api@3.3.9/serverless";

Deno.serve(async (request: Request) => {
  const url = new URL(request.url);
  if (request.method !== "GET" || !url.pathname.endsWith("/health")) {
    return Response.json({detail:"Not found"},{status:404});
  }
  try {
    const response = await handleRequest(new Request("https://preview.invalid/login/channels"), {
      QQ_PLAYBACK_HINTS_ENABLED:"0", QQ_PLAYBACK_FALLBACK_ENABLED:"0", QQ_UNVERIFIED_WRITES_ENABLED:"0"
    });
    const result = await response.json();
    return Response.json({ok:response.ok, adapter:"3.3.9", mode:"compatibility-preview", capabilityStatus:response.status, configured:false, result}, {headers:{"Cache-Control":"no-store"}});
  } catch (error) {
    console.error("music preview capability probe failed", error instanceof Error ? error.name : "unknown");
    return Response.json({ok:false, detail:"Runtime compatibility check failed"},{status:502});
  }
});
