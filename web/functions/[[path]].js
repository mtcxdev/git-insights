// Private data is served only by the authenticated Worker. Protect the dashboard document, too.
const origin="https://git-insights.pages.dev";
const noStore={"Cache-Control":"no-store","Referrer-Policy":"no-referrer","X-Content-Type-Options":"nosniff","X-Frame-Options":"DENY","Permissions-Policy":"camera=(), microphone=(), geolocation=(), payment=()","Strict-Transport-Security":"max-age=31536000","Content-Security-Policy":"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self' https://github.com"};
function redirect(path){return new Response(null,{status:302,headers:{...noStore,Location:path}});}
export async function onRequest(context) {
 const {request,env}=context;
 const url=new URL(request.url),path=url.pathname;
 if(url.origin!==origin)return new Response("Not found",{status:404,headers:noStore});
 const dashboard=path==="/dashboard"||path.startsWith("/dashboard/");
 if(dashboard){
  if(!["GET","HEAD"].includes(request.method))return new Response("Method not allowed",{status:405,headers:noStore});
  if(!env.GI_AUTH)return new Response("Dashboard unavailable",{status:503,headers:noStore});
  let checked;
  try{checked=await env.GI_AUTH.fetch(new Request(origin+"/auth/session",{headers:{Cookie:request.headers.get("Cookie")??""}}));}catch{return new Response("Dashboard unavailable",{status:503,headers:noStore});}
  if(checked.status===401)return redirect("/signin?error=session");
  if(checked.status===403)return redirect("/signin?error=restricted");
  if(checked.status!==204)return new Response("Dashboard unavailable",{status:503,headers:noStore});
  if(path!=="/dashboard")return redirect("/dashboard");
  const asset=await context.next(new Request(origin+"/",request));
  const headers=new Headers(asset.headers);for(const [k,v] of Object.entries(noStore))headers.set(k,v);
  return new Response(request.method==="HEAD"?null:asset.body,{status:asset.status,headers});
 }
 const allowed=path.startsWith("/api/v1/")||path.startsWith("/auth/")||path==="/webhooks/github"||path==="/health";
 if(!allowed)return new Response("Not found",{status:404,headers:noStore});
 if(!env.GI_AUTH)return Response.json({error:"setup_required"},{status:503,headers:noStore});
 return env.GI_AUTH.fetch(request);
}
