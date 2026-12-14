import {test} from "node:test";
import assert from "node:assert/strict";
import {DatabaseSync} from "node:sqlite";
import {readFileSync} from "node:fs";
import {b64,Vault,Sessions,Github} from "./auth.mjs";
import {application} from "./app.mjs";
import {exportReport} from "./report-export.mjs";
import {JobError} from "./jobs.mjs";
import {Schedules} from "./schedules.mjs";

function fixture(){
 const db=new DatabaseSync(":memory:");
 db.exec("PRAGMA foreign_keys=ON");
 for(const name of ["0001_initial.sql","0002_dispatch.sql","0003_refresh.sql","0004_capacity.sql","0005_api_budget.sql","0006_hosted_limits.sql","0007_analysis_runs.sql","0008_interpretations.sql"])db.exec(readFileSync(new URL("./migrations/"+name,import.meta.url),"utf8"));
 function bind(sql,args=[]){return {sql,args,bind:(...values)=>bind(sql,values),first:async()=>db.prepare(sql).get(...args)??null,all:async()=>({results:db.prepare(sql).all(...args)}),run:async()=>({meta:{changes:Number(db.prepare(sql).run(...args).changes)}})};}
 const DB={prepare:sql=>bind(sql),batch:async statements=>{db.exec("BEGIN");try{const rows=statements.map(s=>({meta:{changes:Number(db.prepare(s.sql).run(...s.args).changes)}}));db.exec("COMMIT");return rows;}catch(e){db.exec("ROLLBACK");throw e;}}};
 const origin="https://example.test",env={DB,PUBLIC_ORIGIN:origin,SESSION_KEY:b64(new Uint8Array(32).fill(9)),GITHUB_CLIENT_ID:"fixture",GITHUB_APP_ID:"7",GITHUB_WEBHOOK_SECRET:"fixture-secret",AUTH_BROKER_SECRET:"s".repeat(40),SCAN_QUEUE:{send:async()=>{}}};
 const sessions=new Sessions(env),github={identity:async token=>({id:token==="alice"?1:2,login:token}),authorize:async(token,actor,iid,rid)=>{if(token!=="alice"||actor!==1||iid!==7||rid!==8)throw new JobError(403,"repository_unavailable");return {installation_id:7,repository_id:8,full_name:"owner/repo",private:true};}};
 const app=application({githubFactory:()=>github,sessionFactory:()=>sessions});
 const call=(path,{method="GET",sid,token,data,headers={}}={})=>app.fetch(new Request(origin+path,{method,headers:{...(sid?{Cookie:"__Host-gi_session="+sid}:{}),...(token?{Authorization:"Bearer "+token}:{}),...(data!==undefined?{"Content-Type":"application/json"}:{}),...headers},body:data===undefined?undefined:JSON.stringify(data)}),env);
 const login=async(id,token)=>(await sessions.create({id,login:token},{access_token:token,expires_at:Math.floor(Date.now()/1000)+3600})).sid;
 const webhook=async(data,event,id="12345678-abcd-abcd-abcd-123456789abc",bad=false)=>{const raw=JSON.stringify(data),key=await crypto.subtle.importKey("raw",new TextEncoder().encode(env.GITHUB_WEBHOOK_SECRET),{name:"HMAC",hash:"SHA-256"},false,["sign"]);const sig=Array.from(new Uint8Array(await crypto.subtle.sign("HMAC",key,new TextEncoder().encode(raw))),x=>x.toString(16).padStart(2,"0")).join("");return app.fetch(new Request(origin+"/webhooks/github",{method:"POST",headers:{"X-GitHub-Delivery":id,"X-GitHub-Event":event,"X-Hub-Signature-256":"sha256="+(bad?"0".repeat(64):sig)},body:raw}),env);};
 return {db,env,sessions,app,github,call,login,webhook,origin};
}
test("vault binds ciphertext to context",async()=>{const vault=new Vault(b64(new Uint8Array(32).fill(1))),cipher=await vault.seal({token:"secret"},"one");assert.deepEqual(await vault.open(cipher,"one"),{token:"secret"});await assert.rejects(vault.open(cipher,"two"));assert.ok(!cipher.includes("secret"));});
test("OAuth state is browser-bound and consumed once",async()=>{const f=fixture(),login=await f.sessions.begin(),params=new URL(login.url).searchParams,state=params.get("state");await assert.rejects(f.sessions.consume(state,"a".repeat(43)),JobError);const verifier=await f.sessions.consume(state,login.browser);assert.equal(params.get("code_challenge"),b64(await crypto.subtle.digest("SHA-256",new TextEncoder().encode(verifier))));await assert.rejects(f.sessions.consume(state,login.browser),JobError);});
test("session token rotation and revocation",async()=>{const f=fixture(),sid=await f.login(1,"alice"),s=await f.sessions.session(sid),token=await f.sessions.cli(s);assert.equal((await f.sessions.session(token,true)).actor,1);await f.sessions.cli(s);await assert.rejects(f.sessions.session(token,true),JobError);await f.sessions.revoke(s.hash);await assert.rejects(f.sessions.session(sid),JobError);});
test("workspace creation requires same origin and tenant-scoped reads",async()=>{const f=fixture(),a=await f.login(1,"alice"),b=await f.login(2,"bob");assert.equal((await f.call("/api/v1/dashboard")).status,401);assert.equal((await f.call("/api/v1/workspaces",{method:"POST",sid:a,data:{name:"Team"}})).status,403);const headers={Origin:f.origin};const res=await f.call("/api/v1/workspaces",{method:"POST",sid:a,data:{name:"Team"},headers});assert.equal(res.status,201);const {id}=await res.json();assert.equal((await f.call("/api/v1/workspaces/"+id+"/dashboard",{sid:b})).status,404);const connected=await f.call("/api/v1/workspaces/"+id+"/repositories",{method:"POST",sid:a,data:{installation_id:7,repository_id:8},headers});assert.equal(connected.status,201);const result=await f.call("/api/v1/workspaces/"+id+"/dashboard",{sid:a});assert.equal(result.status,200);assert.equal((await result.json()).repositories[0].full_name,"owner/repo");});
test("broker rejects unauthenticated calls and revalidates actor",async()=>{const f=fixture();await f.login(1,"alice");const data={actor:1,installation_id:7,repository_id:8};assert.equal((await f.call("/authorize",{method:"POST",data})).status,404);const result=await f.call("/authorize",{method:"POST",data,token:f.env.AUTH_BROKER_SECRET});assert.equal(result.status,200);assert.equal((await result.json()).allowed,true);assert.equal((await f.call("/authorize",{method:"POST",data:{...data,repository_id:9},token:f.env.AUTH_BROKER_SECRET})).status,403);});
test("signed revocation is atomic and body replay is rejected",async()=>{const f=fixture(),sid=await f.login(1,"alice"),payload={action:"revoked",sender:{id:1}};assert.equal((await f.webhook(payload,"github_app_authorization",undefined,true)).status,403);assert.equal((await f.call("/api/v1/dashboard",{sid})).status,200);assert.equal((await (await f.webhook(payload,"github_app_authorization")).json()).accepted,true);assert.equal((await f.call("/api/v1/dashboard",{sid})).status,401);assert.equal((await (await f.webhook(payload,"github_app_authorization","12345679-abcd-abcd-abcd-123456789abc")).json()).accepted,false);});
test("GitHub JWT is signed with RSA SHA-256",async()=>{const pair=await crypto.subtle.generateKey({name:"RSASSA-PKCS1-v1_5",modulusLength:2048,publicExponent:new Uint8Array([1,0,1]),hash:"SHA-256"},true,["sign","verify"]);const pem="-----BEGIN PRIVATE KEY-----\n"+b64(await crypto.subtle.exportKey("pkcs8",pair.privateKey))+"\n-----END PRIVATE KEY-----";const gh=new Github({GITHUB_APP_ID:"7",GITHUB_PRIVATE_KEY:pem},null,()=>1000);const [header,payload,sig]=(await gh.jwt()).split(".");const decode=s=>Uint8Array.from(atob(s.replaceAll("-","+").replaceAll("_","/").padEnd(Math.ceil(s.length/4)*4,"=")),c=>c.charCodeAt(0));assert.equal(JSON.parse(new TextDecoder().decode(decode(payload))).exp,1540);assert.ok(await crypto.subtle.verify("RSASSA-PKCS1-v1_5",pair.publicKey,decode(sig),new TextEncoder().encode(header+"."+payload)));});
test("exports treat repository text as data",()=>{const report={result:[{name:" =1+1",path:"<script>bad</script>"}]};assert.ok(exportReport(report,"csv").text.includes("' =1+1"));assert.ok(!exportReport(report,"html").text.includes("<script>"));assert.ok(!exportReport(report,"markdown").text.includes("<script>"));});

test("only one distributed refresh rotates the credential",async()=>{
 const f=fixture();let now=1000,calls=0,release;
 const github={refresh:async()=>{calls++;await new Promise(r=>release=r);return {access_token:"new",expires_at:2000,refresh_token:"rotated",refresh_expires_at:3000};}};
 const s=new Sessions(f.env,()=>now,github),session=await s.create({id:1,login:"alice"},{access_token:"old",expires_at:1100,refresh_token:"refresh",refresh_expires_at:3000});
 now=1060;const first=s.session(session.sid);while(!release)await new Promise(r=>setTimeout(r,1));
 await assert.rejects(s.session(session.sid),e=>e instanceof JobError&&e.code==="refresh_in_progress");
 release();assert.equal((await first).token,"new");assert.equal((await s.session(session.sid)).token,"new");assert.equal(calls,1);
});
test("ambiguous refresh fails closed rather than replaying rotating token",async()=>{
 const f=fixture();let now=1000,calls=0;const s=new Sessions(f.env,()=>now,{refresh:async()=>{calls++;throw new Error("network");}});
 const session=await s.create({id:1,login:"alice"},{access_token:"old",expires_at:1100,refresh_token:"refresh",refresh_expires_at:3000});now=1060;
 await assert.rejects(s.session(session.sid),JobError);await assert.rejects(s.session(session.sid),JobError);assert.equal(calls,1);
});
test("schedule claim creates one job and unchanged snapshot is reused",async()=>{
 const f=fixture(),sid=await f.login(1,"alice"),headers={Origin:f.origin};
 const w=(await (await f.call("/api/v1/workspaces",{method:"POST",sid,data:{name:"Team"},headers})).json()).id;
 await f.call("/api/v1/workspaces/"+w+"/repositories",{method:"POST",sid,data:{installation_id:7,repository_id:8},headers});
 let now=1000;const schedules=new Schedules(f.env,()=>now),auth=(...args)=>f.github.authorize("alice",...args);
 const id=await schedules.create(1,w,8,{interval_seconds:900},auth),sha="a".repeat(40);
 const item=await schedules.claim();assert.equal(item.id,id);assert.equal(await schedules.claim(),null);
 assert.ok(await schedules.complete(item,sha));assert.equal(await schedules.complete(item,sha),null);
 f.db.exec("UPDATE jobs SET status='succeeded'");now+=900;
 assert.equal(await schedules.complete(await schedules.claim(),sha),null);
 assert.equal(f.db.prepare("SELECT count(*) n FROM jobs").get().n,1);
 await schedules.disable(1,w,id,auth);now+=900;assert.equal(await schedules.claim(),null);
});

test("authenticated API request budget returns 429",async()=>{
 const f=fixture(),sid=await f.login(1,"alice");
 const bucket=Math.floor(Date.now()/60000);
 f.db.prepare("INSERT INTO api_budget VALUES(?,?,?)").run(1,bucket,120);
 assert.equal((await f.call("/api/v1/dashboard",{sid})).status,429);
});

test("account deletion removes sessions and owned workspaces without deleting other owners",async()=>{
 const f=fixture(),alice=await f.login(1,"alice"),bob=await f.login(2,"bob"),headers={Origin:f.origin};
 const create=async sid=>(await (await f.call("/api/v1/workspaces",{method:"POST",sid,data:{name:"Team"},headers})).json()).id;
 const owned=await create(alice),shared=await create(bob);
 f.db.prepare("INSERT INTO members VALUES(?,1,'member')").run(shared);
 assert.equal((await f.call("/api/v1/account",{method:"DELETE",sid:alice,data:{confirm:"no"},headers})).status,400);
 assert.equal((await f.call("/api/v1/account",{method:"DELETE",sid:alice,data:{confirm:"DELETE"},headers})).status,200);
 assert.equal((await f.call("/api/v1/dashboard",{sid:alice})).status,401);
 assert.equal(f.db.prepare("SELECT count(*) AS n FROM workspaces WHERE id=?").get(owned).n,0);
 assert.equal(f.db.prepare("SELECT count(*) AS n FROM workspaces WHERE id=?").get(shared).n,1);
 assert.equal((await f.call("/api/v1/dashboard",{sid:bob})).status,200);
});
test("workspace deletion is owner-only and requires confirmation",async()=>{
 const f=fixture(),alice=await f.login(1,"alice"),bob=await f.login(2,"bob"),headers={Origin:f.origin};
 const w=(await (await f.call("/api/v1/workspaces",{method:"POST",sid:alice,data:{name:"Team"},headers})).json()).id;
 f.db.prepare("INSERT INTO members VALUES(?,2,'member')").run(w);
 const path="/api/v1/workspaces/"+w;
 assert.equal((await f.call(path,{method:"DELETE",sid:bob,data:{confirm:"DELETE"},headers})).status,404);
 assert.equal((await f.call(path,{method:"DELETE",sid:alice,data:{confirm:"DELETE"},headers})).status,200);
 assert.equal(f.db.prepare("SELECT count(*) AS n FROM members WHERE workspace_id=?").get(w).n,0);
});


test("GitHub fetch refuses redirects with Workers-compatible manual mode",async()=>{
 let calls=0;
 const gh=new Github({GITHUB_APP_ID:"7",GITHUB_CLIENT_ID:"fixture",GITHUB_CLIENT_SECRET:"fixture-secret",PUBLIC_ORIGIN:"https://example.test"},async(url,options)=>{
  calls++;assert.equal(options.redirect,"manual");
  return new Response(null,{status:302,headers:{Location:"https://untrusted.example.test"}});
 });
 await assert.rejects(gh.exchange("code","verifier"),e=>e instanceof JobError&&e.code==="login_failed");
 await assert.rejects(gh.identity("fixture-token"),e=>e instanceof JobError&&e.code==="github_unavailable");
 assert.equal(calls,2);
});


test("default GitHub transport preserves the Worker global fetch receiver",async()=>{
 const original=globalThis.fetch;
 try{
  let calls=0;
  globalThis.fetch=async function(url,options){
   if(this!==globalThis)throw new TypeError("Illegal invocation: function called with incorrect this reference");
   calls++;
   assert.equal(options.redirect,"manual");
   if(url==="https://github.com/login/oauth/access_token"){
    assert.equal(typeof options.body,"string");
    assert.equal(new URLSearchParams(options.body).get("code"),"fixture-code");
    return Response.json({access_token:"fixture-token",expires_in:3600});
   }
   assert.equal(url,"https://api.github.com/user");
   return Response.json({id:1,login:"fixture"});
  };
  const gh=new Github({GITHUB_APP_ID:"7",GITHUB_CLIENT_ID:"fixture",GITHUB_CLIENT_SECRET:"fixture-secret",PUBLIC_ORIGIN:"https://example.test"});
  const tokens=await gh.exchange("fixture-code","fixture-verifier");
  assert.equal(tokens.access_token,"fixture-token");
  assert.deepEqual(await gh.identity(tokens.access_token),{id:1,login:"fixture"});
  assert.equal(calls,2);
 }finally{globalThis.fetch=original;}
});


test("browser session gate rejects missing and revoked cookies",async()=>{const f=fixture();assert.equal((await f.call("/auth/session")).status,401);const sid=await f.login(1,"alice");assert.equal((await f.call("/auth/session",{sid})).status,204);await f.sessions.revoke((await f.sessions.session(sid)).hash);assert.equal((await f.call("/auth/session",{sid})).status,401);});


test("analysis API is authenticated, origin-bound and creator-scoped",async()=>{
 const f=fixture(),sid=await f.login(1,"alice"),other=await f.login(2,"bob"),headers={Origin:f.origin};
 const w=(await (await f.call("/api/v1/workspaces",{method:"POST",sid,data:{name:"Team"},headers})).json()).id;
 await f.call("/api/v1/workspaces/"+w+"/repositories",{method:"POST",sid,data:{installation_id:7,repository_id:8},headers});
 const base="/api/v1/workspaces/"+w+"/analyses",data={mode:"all",request_key:"d".repeat(32)};
 assert.equal((await f.call(base,{method:"POST",sid,data})).status,403);
 const response=await f.call(base,{method:"POST",sid,data,headers});assert.equal(response.status,202);const {id}=await response.json();
 assert.equal((await f.call(base+"/"+id,{sid:other})).status,404);
 const detail=await (await f.call(base+"/"+id,{sid})).json();assert.equal(detail.items[0].status,"pending");
 assert.equal((await f.call(base+"/"+id+"/cancel",{method:"POST",sid,data:{},headers})).status,200);
 assert.equal((await (await f.call(base+"/"+id,{sid})).json()).status,"cancelled");
});


test("AI interpretation export is labeled and evidence remains separate",async()=>{
 const report={schema_version:2,command:"comprehensive",scope:{resolved_revision:"a".repeat(40)},result:{sections:{overview:{metrics:{commits:1,contributors:1},status:"complete"}},coverage:{status:"partial"}},interpretation:{state:"ready",model:"@cf/openai/gpt-oss-120b",narrative:{summary:"Illustrative interpretation.",findings:[{title:"Finding",severity:"info",detail:"Review the evidence.",evidence:["git-insights:overview"]}],recommendations:[],limitations:[]}}};
 const md=exportReport(report,"markdown").text;assert.ok(md.includes("## AI interpretation"));assert.ok(md.includes("Illustrative interpretation."));assert.ok(md.includes("## Overview"));assert.ok(md.includes("verify against the evidence"));
});

test("OAuth attempts are bounded and expired rows are removed before admission",async()=>{
 const f=fixture(),now=Math.floor(Date.now()/1000);
 const insert=f.db.prepare("INSERT INTO oauth_attempts VALUES(?,?,?,?)");
 for(let i=0;i<256;i++)insert.run(String(i),"browser","cipher",now+600);
 await assert.rejects(f.sessions.begin(),e=>e.code==="login_capacity");
 f.db.prepare("UPDATE oauth_attempts SET expires_at=? WHERE state_hash='0'").run(now-1);
 await f.sessions.begin();
 assert.equal(f.db.prepare("SELECT count(*) n FROM oauth_attempts").get().n,256);
});
