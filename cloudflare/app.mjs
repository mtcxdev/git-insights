// Native public dashboard and private authorization broker.
import {Github,Sessions,requirePositive,positive} from "./auth.mjs";
import {Jobs,JobError,randomId,sha256,nowSeconds} from "./jobs.mjs";
import {exportReport} from "./report-export.mjs";
import {Schedules} from "./schedules.mjs";
import {AnalysisRuns} from "./analysis-runs.mjs";
import {Interpretations} from "./interpretation.mjs";
const enc=new TextEncoder();
const ID="[a-f0-9]{32}";
// Optional deployment-specific gate for an operator-only hosted pilot.
function requireHostedActor(env,actor){
 if(env.GI_ALLOWED_GITHUB_ACTOR!==undefined && String(actor)!==env.GI_ALLOWED_GITHUB_ACTOR)throw new JobError(403,"hosted_pilot_restricted");
}
function requireHostedConfig(env){
 if(env.GI_ALLOWED_GITHUB_ACTOR!==undefined && (!/^[1-9]\d*$/.test(env.GI_ALLOWED_GITHUB_ACTOR)||!["GITHUB_APP_ID","GITHUB_CLIENT_ID","GITHUB_CLIENT_SECRET","GITHUB_PRIVATE_KEY","GITHUB_WEBHOOK_SECRET","SESSION_KEY"].every(k=>typeof env[k]==="string"&&env[k].length)))throw new JobError(503,"setup_required");
}
function json(data,status=200,headers={}){return Response.json(data,{status,headers:{"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","Referrer-Policy":"no-referrer",...headers}});}
function cookie(request,name){return (request.headers.get("Cookie")??"").split(";").map(x=>x.trim()).find(x=>x.startsWith(name+"="))?.slice(name.length+1)??"";}
function setCookie(name,value,age){return name+"="+value+"; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age="+age;}
function redirect(location,cookies){const headers=new Headers({Location:location,"Cache-Control":"no-store","Referrer-Policy":"no-referrer"});for(const c of cookies)headers.append("Set-Cookie",c);return new Response(null,{status:302,headers});}
async function bytes(request,max){
 const reader=request.body?.getReader();if(!reader)throw new JobError(400,"invalid_body");
 let size=0;const chunks=[];
 try{while(true){const {value,done}=await reader.read();if(done)break;size+=value.length;if(size>max){await reader.cancel();throw new JobError(413,"request_too_large");}chunks.push(value);}}finally{reader.releaseLock();}
 const out=new Uint8Array(size);let offset=0;for(const c of chunks){out.set(c,offset);offset+=c.length;}return out;
}
async function body(request){
 if(request.headers.get("Content-Type")?.split(";")[0]!=="application/json")throw new JobError(415,"json_required");
 const raw=await bytes(request,65536);
 try{const data=JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(raw));if(!data||typeof data!=="object"||Array.isArray(data))throw new Error();return data;}catch{throw new JobError(400,"invalid_json");}
}
async function secretMatch(request,secret){
 if(typeof secret!=="string"||secret.length<32)return false;
 const key=await crypto.subtle.importKey("raw",enc.encode(secret),{name:"HMAC",hash:"SHA-256"},false,["sign","verify"]);
 const expected=await crypto.subtle.sign("HMAC",key,enc.encode("Bearer "+secret));
 return crypto.subtle.verify("HMAC",key,expected,enc.encode(request.headers.get("Authorization")??""));
}
async function webhook(request,env){
 const raw=await bytes(request,2*1024*1024),sig=request.headers.get("X-Hub-Signature-256")??"",id=(request.headers.get("X-GitHub-Delivery")??"").toLowerCase(),event=request.headers.get("X-GitHub-Event")??"";
 if(!env.GITHUB_WEBHOOK_SECRET||!/^sha256=[a-f0-9]{64}$/.test(sig)||! /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(id))throw new JobError(403,"invalid_signature");
 const key=await crypto.subtle.importKey("raw",enc.encode(env.GITHUB_WEBHOOK_SECRET),{name:"HMAC",hash:"SHA-256"},false,["verify"]);
 const signature=Uint8Array.from(sig.slice(7).match(/../g),x=>parseInt(x,16));
 if(!await crypto.subtle.verify("HMAC",key,signature,raw))throw new JobError(403,"invalid_signature");
 let data;try{data=JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(raw));}catch{throw new JobError(400,"invalid_json");}
 if(!data||typeof data!=="object"||Array.isArray(data))throw new JobError(400,"invalid_json");
 const db=env.DB,stmt=(sql,...args)=>db.prepare(sql).bind(...args),digest=await sha256(raw),now=nowSeconds(),iid=data.installation?.id,rid=data.repository?.id;
 const statements=[stmt("INSERT INTO deliveries VALUES(?,?,?)",id,digest,now)];
 if(event==="installation"&&["deleted","suspend"].includes(data.action)&&positive(iid))statements.push(stmt("DELETE FROM repositories WHERE installation_id=?",iid));
 if(event==="installation_repositories"&&data.action==="removed"&&positive(iid)&&Array.isArray(data.repositories_removed)){
  const ids=[...new Set(data.repositories_removed.map(x=>x.id))];if(ids.some(x=>!positive(x))||ids.length>500)throw new JobError(400,"invalid_event");
  // Bounded parameter count per statement.
  for(let i=0;i<ids.length;i+=50){const chunk=ids.slice(i,i+50);statements.push(stmt("DELETE FROM repositories WHERE installation_id=? AND repository_id IN ("+chunk.map(()=>"?").join(",")+")",iid,...chunk));}
 }
 if(event==="repository"&&["deleted","transferred","privatized"].includes(data.action)&&positive(iid)&&positive(rid))statements.push(stmt("DELETE FROM repositories WHERE installation_id=? AND repository_id=?",iid,rid));
 if(event==="github_app_authorization"&&data.action==="revoked"&&positive(data.sender?.id)){
  const user=data.sender.id;statements.push(stmt("DELETE FROM sessions WHERE user_id=?",user),stmt("UPDATE schedules SET enabled=0,claim_hash=NULL,claim_until=NULL WHERE actor=?",user),stmt("UPDATE jobs SET status='cancelled',lease_hash=NULL,lease_until=NULL,updated_at=? WHERE requested_by=? AND status IN ('queued','running')",now,user));
 }
 if(event==="push"&&data.deleted===false&&positive(iid)&&positive(rid)&&typeof data.repository.default_branch==="string"&&data.ref==="refs/heads/"+data.repository.default_branch)statements.push(stmt("UPDATE schedules SET next_at=MIN(next_at,?) WHERE enabled=1 AND push_enabled=1 AND repository_id=? AND workspace_id IN (SELECT workspace_id FROM repositories WHERE installation_id=? AND repository_id=?)",now,rid,iid,rid));
 try{await db.batch(statements);}catch(error){if(await stmt("SELECT 1 FROM deliveries WHERE id=? OR digest=?",id,digest).first())return json({accepted:false});throw error;}
 return json({accepted:true});
}
export function application({githubFactory=env=>new Github(env),sessionFactory=env=>new Sessions(env)}={}){
 return {async fetch(request,env){
  let oauthStage=null;
  try{
   const url=new URL(request.url),path=url.pathname,method=request.method;
   if(path==="/authorize"||path==="/grant"||path==="/resolve"){
    if(method!=="POST"||!await secretMatch(request,env.AUTH_BROKER_SECRET))throw new JobError(404,"not_found");
    const data=await body(request),actor=requirePositive(data.actor),iid=requirePositive(data.installation_id),rid=requirePositive(data.repository_id);
    requireHostedConfig(env);requireHostedActor(env,actor);
    const sessions=sessionFactory(env),github=githubFactory(env);
    const session=await sessions.actor(actor),common={allowed:true,actor,installation_id:iid,repository_id:rid};
    if(path==="/grant")return json({...common,...await github.grant(session.token,actor,iid,rid,data.command)});
    if(path==="/resolve"){
     const repo=await github.authorize(session.token,actor,iid,rid);
     if(data.revision!==null&&data.revision!==undefined&&!/^[a-f0-9]{40}$/.test(data.revision))throw new JobError(400,"invalid_revision");
     return json({...common,revision:data.revision??await github.revision(session.token,repo)});
    }
    const verified=await github.authorize(session.token,actor,iid,rid);return json({...common,private:verified.private});
   }
   if(url.origin!==env.PUBLIC_ORIGIN)throw new JobError(404,"not_found");
   if(path==="/health"&&method==="GET")return json({status:"ok"});
   requireHostedConfig(env);
   if(path==="/webhooks/github"&&method==="POST")return await webhook(request,env);
   if(path==="/auth/session"&&method==="GET"){
    const session=await sessionFactory(env).session(cookie(request,"__Host-gi_session"));
    requireHostedActor(env,session.actor);
    const identity=await githubFactory(env).identity(session.token);
    if(identity.id!==session.actor)throw new JobError(401,"authentication_required");
    return new Response(null,{status:204,headers:{"Cache-Control":"no-store"}});
   }
   if(!path.startsWith("/api/v1/")&&!path.startsWith("/auth/")){
    if(method!=="GET"&&method!=="HEAD"||path.startsWith("/internal/")||path.startsWith("/runner/")||path.startsWith("/service/"))throw new JobError(404,"not_found");
    if(path==="/dashboard"||path.startsWith("/dashboard/")){
     const session=await sessionFactory(env).session(cookie(request,"__Host-gi_session"));
     requireHostedActor(env,session.actor);
     if((await githubFactory(env).identity(session.token)).id!==session.actor)throw new JobError(401,"authentication_required");
    }
    const res=await env.ASSETS.fetch(request),headers=new Headers(res.headers);
    headers.set("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'");
    headers.set("X-Content-Type-Options","nosniff");return new Response(res.body,{status:res.status,headers});
   }
   const db=env.DB,stmt=(sql,...args)=>db.prepare(sql).bind(...args),sessions=sessionFactory(env),github=githubFactory(env),jobs=new Jobs(env);
   if(method==="GET"&&path==="/auth/login"){
    const login=await sessions.begin();return redirect(login.url,[setCookie("__Host-gi_oauth",login.browser,600)]);
   }
   if(method==="GET"&&path==="/auth/callback"){
    oauthStage="consume_state";
    const verifier=await sessions.consume(url.searchParams.get("state")??"",cookie(request,"__Host-gi_oauth"));
    const code=url.searchParams.get("code");if(!code||code.length>1024||!/^[!-~]+$/.test(code))throw new JobError(403,"login_failed");
    oauthStage="exchange_token";
    const tokens=await github.exchange(code,verifier);
    oauthStage="verify_identity";
    const identity=await github.identity(tokens.access_token);
    requireHostedActor(env,identity.id);
    oauthStage="create_session";
    const session=await sessions.create(identity,tokens);
    const old=cookie(request,"__Host-gi_session");if(old)await sessions.revoke(await sha256(old));
    return redirect("/dashboard",[setCookie("__Host-gi_session",session.sid,Math.max(0,session.expires-nowSeconds())),setCookie("__Host-gi_oauth","",0)]);
   }
   const auth=request.headers.get("Authorization"),bearer=auth!==null;
   if(bearer&&!auth.startsWith("Bearer "))throw new JobError(401,"authentication_required");
   if(!bearer&&method!=="GET"&&request.headers.get("Origin")!==env.PUBLIC_ORIGIN)throw new JobError(403,"origin_required");
   const credential=bearer?auth.slice(7):cookie(request,"__Host-gi_session"),session=await sessions.session(credential,bearer),actor=session.actor,token=session.token;
   requireHostedActor(env,actor);
   const budget=await stmt("INSERT INTO api_budget VALUES(?,?,1) ON CONFLICT(actor,bucket) DO UPDATE SET requests=MIN(requests+1,121) RETURNING requests",actor,Math.floor(nowSeconds()/60)).first();
   if(budget.requests>120)return json({error:"rate_limited"},429,{"Retry-After":"60"});
   const identity=await github.identity(token);if(identity.id!==actor)throw new JobError(401,"authentication_required");
   const authorize=(uid,iid,rid)=>{if(uid!==actor)throw new JobError(403,"identity_mismatch");return github.authorize(token,actor,iid,rid);};
   const membership=async(w,write=false,owner=false)=>{const row=await stmt("SELECT role FROM members WHERE workspace_id=? AND user_id=?",w,actor).first();if(!row||write&&row.role==="viewer"||owner&&row.role!=="owner")throw new JobError(404,"resource_unavailable");return row.role;};
   if(method==="POST"&&path==="/api/v1/logout"){await sessions.revoke(await sha256(credential),bearer);return json({ok:true},200,{"Set-Cookie":setCookie("__Host-gi_session","",0)});}
   if(method==="POST"&&path==="/api/v1/cli-token"){if(bearer)throw new JobError(403,"browser_session_required");await body(request);return json({token:await sessions.cli(session)},201);}
   if(method==="DELETE"&&path==="/api/v1/account"){
    if(bearer)throw new JobError(403,"browser_session_required");
    if((await body(request)).confirm!=="DELETE")throw new JobError(400,"confirmation_required");
    await db.batch([stmt("DELETE FROM workspaces WHERE id IN (SELECT workspace_id FROM members WHERE user_id=? AND role='owner')",actor),stmt("DELETE FROM jobs WHERE requested_by=?",actor),stmt("DELETE FROM schedules WHERE actor=?",actor),stmt("DELETE FROM members WHERE user_id=?",actor),stmt("DELETE FROM sessions WHERE user_id=?",actor),stmt("DELETE FROM users WHERE id=?",actor)]);
    return json({ok:true},200,{"Set-Cookie":setCookie("__Host-gi_session","",0)});
   }
   let deleteMatch=path.match(new RegExp("^/api/v1/workspaces/("+ID+")$"));
   if(method==="DELETE"&&deleteMatch){
    if((await body(request)).confirm!=="DELETE")throw new JobError(400,"confirmation_required");
    const result=await stmt("DELETE FROM workspaces WHERE id=? AND EXISTS(SELECT 1 FROM members WHERE workspace_id=? AND user_id=? AND role='owner')",deleteMatch[1],deleteMatch[1],actor).run();
    if(!result.meta.changes)throw new JobError(404,"resource_unavailable");return json({ok:true});
   }
   if(method==="GET"&&path==="/api/v1/dashboard")return json({account:identity,features:{analysis_runs:env.GI_ENABLE_ANALYSES==="1"},workspaces:(await stmt("SELECT w.*,m.role FROM workspaces w JOIN members m ON m.workspace_id=w.id WHERE m.user_id=? ORDER BY w.created_at,w.id",actor).all()).results});
   if(method==="POST"&&path==="/api/v1/workspaces"){
    const {name}=await body(request);if(typeof name!=="string"||!name.trim()||name.trim().length>100||/[\x00-\x1f\x7f]/.test(name))throw new JobError(400,"invalid_name");
    const id=randomId();await db.batch([stmt("INSERT INTO workspaces VALUES(?,?,?)",id,name.trim(),nowSeconds()),stmt("INSERT INTO members VALUES(?,?,'owner')",id,actor)]);return json({id},201);
   }
   if(method==="GET"&&path==="/api/v1/installations")return json(await github.installations(token));
   let match=path.match(/^\/api\/v1\/installations\/([1-9]\d*)\/repositories$/);
   if(method==="GET"&&match)return json(await github.repositories(token,Number(match[1])));
   match=path.match(new RegExp("^/api/v1/workspaces/("+ID+")/(.+)$"));if(!match)throw new JobError(404,"not_found");
   const [,w,rest]=match;
   if(method==="GET"&&rest==="dashboard"){
    await membership(w);
    const rows=(await stmt("SELECT * FROM repositories WHERE workspace_id=? ORDER BY full_name LIMIT 100",w).all()).results,repositories=[];
    for(const row of rows)repositories.push(await authorize(actor,row.installation_id,row.repository_id));
    await membership(w);
    const current=(await stmt("SELECT repository_id,installation_id FROM repositories WHERE workspace_id=?",w).all()).results;
    const allowed=new Map(current.map(x=>[x.repository_id,x.installation_id]));
    const visible=repositories.filter(x=>allowed.get(x.repository_id)===x.installation_id),ids=new Set(visible.map(x=>x.repository_id));
    const list=(await stmt("SELECT id,repository_id,revision,status,created_at,options FROM jobs WHERE workspace_id=? ORDER BY created_at DESC,id LIMIT 100",w).all()).results;
    return json({repositories:visible,jobs:list.filter(x=>ids.has(x.repository_id)).map(({options,...x})=>({...x,command:JSON.parse(options).command}))});
   }
   if(method==="POST"&&rest==="repositories"){
    await membership(w,true);const data=await body(request),iid=requirePositive(data.installation_id),rid=requirePositive(data.repository_id),repo=await authorize(actor,iid,rid);
    const result=await stmt("INSERT INTO repositories(workspace_id,repository_id,installation_id,full_name,private) SELECT ?,?,?,?,? FROM members WHERE workspace_id=? AND user_id=? AND role IN ('owner','member') ON CONFLICT(workspace_id,repository_id) DO UPDATE SET full_name=excluded.full_name,private=excluded.private WHERE repositories.installation_id=excluded.installation_id",w,rid,iid,repo.full_name,Number(repo.private),w,actor).run();
    if(!result.meta.changes)throw new JobError(409,"connection_changed");return json({ok:true},201);
   }
   match=rest.match(/^repositories\/([1-9]\d*)$/);
   if(method==="DELETE"&&match){if((await body(request)).confirm!=="DELETE")throw new JobError(400,"confirmation_required");await membership(w,true,true);await stmt("DELETE FROM repositories WHERE workspace_id=? AND repository_id=? AND EXISTS(SELECT 1 FROM members WHERE workspace_id=? AND user_id=? AND role='owner')",w,requirePositive(Number(match[1])),w,actor).run();return json({ok:true});}
   if(rest==="schedules"&&method==="GET")return json(await new Schedules(env).list(actor,w,authorize));
   if(rest==="schedules"&&method==="POST"){const data=await body(request);return json({id:await new Schedules(env).create(actor,w,requirePositive(data.repository_id),data,authorize)},201);}
   match=rest.match(new RegExp("^schedules/("+ID+")/disable$"));
   if(method==="POST"&&match){await new Schedules(env).disable(actor,w,match[1],authorize);return json({ok:true});}
   if(rest==="analyses"&&method==="POST")return json({id:await new AnalysisRuns(env).create(actor,w,await body(request))},202);
   if(rest==="analyses"&&method==="GET")return json(await new AnalysisRuns(env).list(actor,w));
   match=rest.match(new RegExp("^analyses/("+ID+")(?:/(cancel|retry))?$"));
   if(match){
    const runs=new AnalysisRuns(env),id=match[1],action=match[2];
    if(method==="GET"&&!action)return json(await runs.detail(actor,w,id,authorize));
    if(method==="POST"&&action==="cancel"){await runs.cancel(actor,w,id);return json({ok:true});}
    if(method==="POST"&&action==="retry"){const data=await body(request);return json({id:await runs.retry(actor,w,id,data.request_key,authorize)},202);}
   }
   if(method==="POST"&&rest==="jobs"){
    const data=await body(request),rid=requirePositive(data.repository_id),repo=await jobs.repository(actor,w,rid,true),verified=await authorize(actor,repo.installation_id,rid);
    const revision=data.revision??await github.revision(token,verified);return json({id:await jobs.submit(actor,w,rid,revision,data.options??{},authorize)},202);
   }
   match=rest.match(new RegExp("^jobs/("+ID+")/interpretation$"));
   if(match){
    if(env.GI_ENABLE_AI!=="1")throw new JobError(404,"not_found");
    const ai=new Interpretations(env);
    if(method==="GET")return json(await ai.read(actor,w,match[1],authorize));
    if(method==="POST")return json(await ai.request(actor,w,match[1],await body(request),authorize),202);
   }
   match=rest.match(new RegExp("^jobs/("+ID+")(?:/(report|export|cancel))?$"));
   if(match){
    const [,id,action]=match;
    if(method==="GET"&&(action==="report"||action==="export")){
     const raw=await jobs.report(actor,w,id,authorize);
     if(action==="report")return new Response(raw,{headers:{"Content-Type":"application/json","Cache-Control":"no-store","X-Content-Type-Options":"nosniff"}});
     const fmt=url.searchParams.get("format")??"json",report=JSON.parse(new TextDecoder().decode(raw));
     delete report.interpretation;
     if(env.GI_ENABLE_AI==="1"&&report.schema_version===2&&fmt!=="json"){
      const interpretation=await new Interpretations(env).read(actor,w,id,authorize);
      if(interpretation.state==="ready")report.interpretation=interpretation;
     }
     const output=exportReport(report,fmt);
     return new Response(output.text,{headers:{"Content-Type":output.mime,"Content-Disposition":'attachment; filename="git-insights.'+output.ext+'"',"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","Content-Security-Policy":"default-src 'none'; sandbox"}});
    }
    if(method==="GET"&&!action||method==="POST"&&action==="cancel"){
     const row=await stmt("SELECT id,repository_id,requested_by,revision,status,created_at,options FROM jobs WHERE workspace_id=? AND id=?",w,id).first();
     if(!row)throw new JobError(404,"resource_unavailable");
     const repo=await jobs.repository(actor,w,row.repository_id,method==="POST");await authorize(actor,repo.installation_id,row.repository_id);
     if(method==="POST"){
      if(repo.role!=="owner"&&row.requested_by!==actor)throw new JobError(404,"resource_unavailable");
      await stmt("UPDATE jobs SET status='cancelled',lease_hash=NULL,lease_until=NULL,updated_at=? WHERE id=? AND workspace_id=? AND status IN ('queued','running') AND EXISTS(SELECT 1 FROM members m WHERE m.workspace_id=? AND m.user_id=? AND (m.role='owner' OR (m.role='member' AND jobs.requested_by=?)))",nowSeconds(),id,w,w,actor,actor).run();return json({ok:true});
     }
     await jobs.repository(actor,w,row.repository_id);const current=await stmt("SELECT id,repository_id,revision,status,created_at,options FROM jobs WHERE workspace_id=? AND id=?",w,id).first();if(!current)throw new JobError(404,"resource_unavailable");const {options,...safe}=current;return json({...safe,command:JSON.parse(options).command});
    }
   }
   throw new JobError(404,"not_found");
  }catch(error){if(oauthStage)console.warn(JSON.stringify({event:"oauth_callback_failed",stage:oauthStage,kind:error instanceof JobError?error.code: error?.name==="TypeError"&&/illegal invocation|incorrect this reference/i.test(String(error.message))?"invalid_fetch_receiver": ["TypeError","OperationError","AbortError","TimeoutError","DataError"].includes(error?.name)?error.name:"unexpected"}));const path=new URL(request.url).pathname;if(path==="/auth/callback")return redirect("/signin?error="+(error instanceof JobError&&error.code==="hosted_pilot_restricted"?"restricted":"oauth"),[setCookie("__Host-gi_oauth","",0)]);if((path==="/dashboard"||path.startsWith("/dashboard/"))&&error instanceof JobError&&[401,403].includes(error.status))return redirect("/signin?error="+(error.status===403?"restricted":"session"),[]);return error instanceof JobError?json({error:error.code},error.status):String(error?.message).includes("object_capacity")?json({error:"object_capacity"},429):json({error:"internal_error"},500);}
 },async scheduled(_event,env){const sessions=sessionFactory(env);await sessions.prune();await env.DB.prepare("DELETE FROM api_budget WHERE bucket<?").bind(Math.floor(nowSeconds()/60)-60).run();await new Schedules(env).tick(sessions,githubFactory(env));}};
}
export default application();
