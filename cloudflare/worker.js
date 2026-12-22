export default {
  async fetch(request, env) {
    if (!env.RENDER_ORIGIN || !env.ORIGIN_TOKEN) {
      return new Response("Proxy não configurado.", { status: 503 });
    }

    const incomingUrl = new URL(request.url);
    const origin = new URL(env.RENDER_ORIGIN);
    origin.pathname = incomingUrl.pathname;
    origin.search = incomingUrl.search;

    const forwarded = new Request(origin.toString(), request);
    const headers = new Headers(forwarded.headers);
    headers.delete("host");
    headers.set("X-Origin-Token", env.ORIGIN_TOKEN);

    const upstreamRequest = new Request(forwarded, { headers });
    const response = await fetch(upstreamRequest);
    const safeHeaders = new Headers(response.headers);
    safeHeaders.set("Cache-Control", "no-store");
    safeHeaders.set("X-Content-Type-Options", "nosniff");
    safeHeaders.set("X-Frame-Options", "DENY");

    return new Response(response.body, {
      status: response.status,
      statusText: response.statusText,
      headers: safeHeaders,
    });
  },
};
