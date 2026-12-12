// Transitional edge gateway: the portable origin remains authoritative.
// The future native Worker must enforce the same authentication/tenant contracts.
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;
    if (path === "/internal" || path.startsWith("/internal/") || /%2f|%5c|%00/i.test(path)) {
      return new Response("Not found", { status: 404, headers: {"Cache-Control":"no-store"} });
    }
    if (url.origin !== env.PUBLIC_ORIGIN) {
      return new Response("Not found", { status:404 });
    }
    if (path.startsWith("/api/v1/") || path.startsWith("/auth/") || path === "/webhooks/github" || path === "/health") {
      const upstream = new URL(env.API_ORIGIN);
      if (upstream.protocol !== "https:" || upstream.username || upstream.password || upstream.pathname !== "/" ||
          upstream.search || upstream.hash || upstream.origin === url.origin) {
        return new Response("Origin not configured", {status:503});
      }
      upstream.pathname = path;
      upstream.search = url.search;
      const headers = new Headers(request.headers);
      for (const name of ["host","x-forwarded-host","x-forwarded-proto","x-forwarded-for","forwarded","cf-access-client-id","cf-access-client-secret"]) headers.delete(name);
      // Cloudflare Access service credentials protect the separately hosted API origin.
      if (!env.ORIGIN_ACCESS_ID || !env.ORIGIN_ACCESS_SECRET) return new Response("Origin not configured",{status:503});
      headers.set("CF-Access-Client-Id",env.ORIGIN_ACCESS_ID);
      headers.set("CF-Access-Client-Secret",env.ORIGIN_ACCESS_SECRET);
      try {
        const response = await fetch(upstream, {method:request.method,headers,body:["GET","HEAD"].includes(request.method)?undefined:request.body,redirect:"manual"});
        const outgoing = new Headers(response.headers);
        outgoing.set("Cache-Control","no-store");
        outgoing.set("Referrer-Policy","no-referrer");
        return new Response(response.body,{status:response.status,headers:outgoing});
      } catch {
        return new Response("Origin unavailable",{status:502,headers:{"Cache-Control":"no-store"}});
      }
    }
    if (request.method !== "GET" && request.method !== "HEAD") return new Response("Method not allowed",{status:405});
    const response=await env.ASSETS.fetch(request);
    const headers=new Headers(response.headers);
    headers.set("X-Content-Type-Options","nosniff");
    headers.set("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'");
    return new Response(response.body,{status:response.status,headers});
  }
};
