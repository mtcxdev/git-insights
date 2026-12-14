// Only the canonical Pages origin may reach the private application Worker.
export async function onRequest({request,env}) {
 const url=new URL(request.url);
 const allowed=url.pathname.startsWith("/api/v1/")||url.pathname.startsWith("/auth/")||url.pathname==="/webhooks/github"||url.pathname==="/health";
 if(url.origin!=="https://git-insights.pages.dev"||!allowed)return new Response("Not found",{status:404});
 if(!env.GI_AUTH)return Response.json({error:"setup_required"},{status:503,headers:{"Cache-Control":"no-store"}});
 return env.GI_AUTH.fetch(request);
}
