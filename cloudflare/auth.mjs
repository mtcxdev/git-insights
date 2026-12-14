// GitHub App authentication for the native Cloudflare control plane.
import {JobError,sha256,nowSeconds} from "./jobs.mjs";
const enc=new TextEncoder(),dec=new TextDecoder();
export function b64(bytes){return btoa(String.fromCharCode(...new Uint8Array(bytes))).replaceAll("+","-").replaceAll("/","_").replace(/=+$/,"");}
function unb64(value){return Uint8Array.from(atob(value.replaceAll("-","+").replaceAll("_","/").padEnd(Math.ceil(value.length/4)*4,"=")),c=>c.charCodeAt(0));}
export const random=()=>b64(crypto.getRandomValues(new Uint8Array(32)));
export const positive=v=>Number.isSafeInteger(v)&&v>0;
export function requirePositive(v){if(!positive(v))throw new JobError(400,"invalid_id");return v;}
function validToken(v){return typeof v==="string"&&/^[!-~]{1,512}$/.test(v);}
export class Vault{
 constructor(secret){this.raw=unb64(secret??"");if(this.raw.length!==32)throw new JobError(503,"session_key_unavailable");}
 async key(){return crypto.subtle.importKey("raw",this.raw,"AES-GCM",false,["encrypt","decrypt"]);}
 async seal(value,context){const iv=crypto.getRandomValues(new Uint8Array(12));const cipher=await crypto.subtle.encrypt({name:"AES-GCM",iv,additionalData:enc.encode(context)},await this.key(),enc.encode(JSON.stringify(value)));return b64(iv)+"."+b64(cipher);}
 async open(value,context){const [iv,data]=value.split(".");return JSON.parse(dec.decode(await crypto.subtle.decrypt({name:"AES-GCM",iv:unb64(iv),additionalData:enc.encode(context)},await this.key(),unb64(data))));}
}
export class Github{
 constructor(env,transport=(...args)=>globalThis.fetch(...args),clock=nowSeconds){this.env=env;this.fetch=transport;this.clock=clock;this.id=Number(env.GITHUB_APP_ID);this.remaining=40;this.installationCache=new Map();this.repositoryCache=new Map();if(!positive(this.id))throw new JobError(503,"github_not_configured");}
 // Workers with older compatibility dates reject redirect:"error" before sending.
 // Manual mode plus the non-2xx checks below refuses redirects without forwarding credentials.
 async request(path,token,payload){
  if(!/^\/(?:user|user\/installations(?:\/[1-9]\d*\/repositories)?|app\/installations\/[1-9]\d*(?:\/access_tokens)?|repositories\/[1-9]\d*(?:\/commits)?)(?:\?[^#]*)?$/.test(path))throw new JobError(500,"invalid_github_route");
  if(--this.remaining<0)throw new JobError(503,"github_request_budget");
  const response=await this.fetch("https://api.github.com"+path,{method:payload?"POST":"GET",redirect:"manual",headers:{Authorization:"Bearer "+token,Accept:"application/vnd.github+json","X-GitHub-Api-Version":"2026-03-10","User-Agent":"git-insights","Content-Type":"application/json"},body:payload?JSON.stringify(payload):undefined,signal:AbortSignal.timeout(15000)});
  if(!response.ok)throw new JobError(response.status===429||response.headers.get("retry-after")||response.headers.get("x-ratelimit-remaining")==="0"?503:[401,403,404].includes(response.status)?403:502,"github_unavailable");
  return response.json();
 }
 async exchange(code,verifier){return this.exchangeToken({code,code_verifier:verifier,redirect_uri:this.env.PUBLIC_ORIGIN+"/auth/callback"});}
 async refresh(refresh_token){return this.exchangeToken({grant_type:"refresh_token",refresh_token});}
 async exchangeToken(params){
  const response=await this.fetch("https://github.com/login/oauth/access_token",{method:"POST",redirect:"manual",headers:{Accept:"application/json","Content-Type":"application/x-www-form-urlencoded"},body:new URLSearchParams({client_id:this.env.GITHUB_CLIENT_ID,client_secret:this.env.GITHUB_CLIENT_SECRET,...params}).toString(),signal:AbortSignal.timeout(15000)});
  if(!response.ok)throw new JobError(403,"login_failed");
  const data=await response.json();
  if(data.error||!validToken(data.access_token)||!positive(data.expires_in))throw new JobError(403,"login_failed");
  const tokens={access_token:data.access_token,expires_at:this.clock()+Math.min(data.expires_in,28800)};
  if(validToken(data.refresh_token)&&positive(data.refresh_token_expires_in)){
   tokens.refresh_token=data.refresh_token;tokens.refresh_expires_at=this.clock()+data.refresh_token_expires_in;
  }
  return tokens;
 }
 async identity(token){const data=await this.request("/user",token);if(!positive(data.id)||typeof data.login!=="string")throw new JobError(502,"github_unavailable");return {id:data.id,login:data.login};}
 async list(path,key,token){
  const rows=[],seen=new Set();
  for(let page=1;page<=100;page++){
   const data=await this.request(path+"?per_page=100&page="+page,token);
   if(!Number.isSafeInteger(data.total_count)||data.total_count<0||!Array.isArray(data[key])||data[key].length>100)throw new JobError(502,"github_incomplete");
   for(const row of data[key]){if(!positive(row.id)||seen.has(row.id))throw new JobError(502,"github_incomplete");seen.add(row.id);rows.push(row);}
   if(rows.length===data.total_count)return rows;
   if(data[key].length<100||rows.length>data.total_count)break;
  }
  throw new JobError(502,"github_incomplete");
 }
 async installations(token){
  if(this.installationCache.has(token))return this.installationCache.get(token);
  const result=(await this.list("/user/installations","installations",token)).filter(x=>x.app_id===this.id&&x.suspended_at===null).map(x=>({id:x.id,account:x.account?.login??""}));
  this.installationCache.set(token,result);return result;
 }
 async repositories(token,iid){
  requirePositive(iid);
  if(!(await this.installations(token)).some(x=>x.id===iid))throw new JobError(403,"repository_unavailable");
  const cacheKey=token+":"+iid;
  if(this.repositoryCache.has(cacheKey))return this.repositoryCache.get(cacheKey);
  const result=(await this.list("/user/installations/"+iid+"/repositories","repositories",token)).map(x=>{
   if(typeof x.full_name!=="string"||!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(x.full_name)||typeof x.private!=="boolean")throw new JobError(502,"github_unavailable");
   return {installation_id:iid,repository_id:x.id,full_name:x.full_name,private:x.private};
  });
  this.repositoryCache.set(cacheKey,result);return result;
 }
 async authorize(token,actor,iid,rid){
  requirePositive(actor);requirePositive(rid);
  if((await this.identity(token)).id!==actor)throw new JobError(403,"identity_mismatch");
  const repo=(await this.repositories(token,iid)).find(x=>x.repository_id===rid);
  if(!repo)throw new JobError(403,"repository_unavailable");
  return repo;
 }
 async revision(token,repo){
  const info=await this.request("/repositories/"+repo.repository_id,token);
  if(info.id!==repo.repository_id||typeof info.default_branch!=="string")throw new JobError(502,"revision_unavailable");
  const rows=await this.request("/repositories/"+repo.repository_id+"/commits?"+new URLSearchParams({sha:info.default_branch,per_page:"1"}),token);
  if(!Array.isArray(rows)||rows.length!==1||!/^[a-f0-9]{40}$/.test(rows[0].sha))throw new JobError(502,"revision_unavailable");
  return rows[0].sha;
 }
 async jwt(){
  // Require PKCS#8 PEM. Convert GitHub's downloaded PKCS#1 key during setup.
  const pem=this.env.GITHUB_PRIVATE_KEY??"";
  if(!pem.includes("-----BEGIN PRIVATE KEY-----"))throw new JobError(503,"github_key_unavailable");
  const der=unb64(pem.replace("-----BEGIN PRIVATE KEY-----","").replace("-----END PRIVATE KEY-----","").replace(/\s/g,""));
  const key=await crypto.subtle.importKey("pkcs8",der,{name:"RSASSA-PKCS1-v1_5",hash:"SHA-256"},false,["sign"]);
  if(key.algorithm.modulusLength<2048)throw new JobError(503,"github_key_unavailable");
  const now=this.clock(),input=b64(enc.encode(JSON.stringify({alg:"RS256",typ:"JWT"})))+"."+b64(enc.encode(JSON.stringify({iat:now-60,exp:now+540,iss:String(this.id)})));
  return input+"."+b64(await crypto.subtle.sign("RSASSA-PKCS1-v1_5",key,enc.encode(input)));
 }
 async grant(token,actor,iid,rid,command){
  this.installationCache.delete(token);this.repositoryCache.delete(token+":"+iid);
  const repo=await this.authorize(token,actor,iid,rid),jwt=await this.jwt(),path="/app/installations/"+iid;
  const install=await this.request(path,jwt);
  if(install.id!==iid||install.app_id!==this.id||install.suspended_at!==null)throw new JobError(403,"installation_unavailable");
  const permissions={contents:"read",metadata:"read"};
  if(["engineering","comprehensive"].includes(command))for(const p of ["pull_requests","issues","actions"])if(install.permissions?.[p]==="read"||install.permissions?.[p]==="write")permissions[p]="read";
  const data=await this.request(path+"/access_tokens",jwt,{repository_ids:[rid],permissions});
  const expires_at=Date.parse(data.expires_at)/1000;
  if(!validToken(data.token)||!Number.isFinite(expires_at)||expires_at<=this.clock()+300||expires_at>this.clock()+3700||!Array.isArray(data.repositories)||data.repositories.length!==1||data.repositories[0].id!==rid||!data.permissions||Object.keys(data.permissions).some(k=>permissions[k]!=="read"||data.permissions[k]!=="read")||Object.keys(permissions).some(k=>data.permissions[k]!=="read"))throw new JobError(503,"invalid_grant");
  return {repo,grant:{token:data.token,expires_at,installation_id:iid,repository_id:rid}};
 }
}
export class Sessions{
 constructor(env,clock=nowSeconds,github=new Github(env)){this.db=env.DB;this.vault=new Vault(env.SESSION_KEY);this.clock=clock;this.env=env;this.github=github;}
 stmt(sql,...args){return this.db.prepare(sql).bind(...args);}
 async begin(){
  const state=random(),browser=random(),verifier=random(),hash=await sha256(state),browserHash=await sha256(browser);
  const now=this.clock(),cipher=await this.vault.seal({verifier},"oauth:"+hash+":"+browserHash);
  const result=await this.db.batch([
   this.stmt("DELETE FROM oauth_attempts WHERE expires_at<=?",now),
   this.stmt("INSERT INTO oauth_attempts SELECT ?,?,?,? WHERE (SELECT count(*) FROM oauth_attempts)<256",hash,browserHash,cipher,now+600)
  ]);
  if(!result[1].meta.changes)throw new JobError(429,"login_capacity");
  const challenge=b64(await crypto.subtle.digest("SHA-256",enc.encode(verifier)));
  const url="https://github.com/login/oauth/authorize?"+new URLSearchParams({client_id:this.env.GITHUB_CLIENT_ID,redirect_uri:this.env.PUBLIC_ORIGIN+"/auth/callback",state,code_challenge:challenge,code_challenge_method:"S256",scope:"offline_access"});
  return {url,browser};
 }
 async consume(state,browser){
  if(!/^[A-Za-z0-9_-]{43}$/.test(state)||!/^[A-Za-z0-9_-]{43}$/.test(browser))throw new JobError(403,"login_failed");
  const hash=await sha256(state),bh=await sha256(browser);
  const row=await this.stmt("DELETE FROM oauth_attempts WHERE state_hash=? AND browser_hash=? AND expires_at>? RETURNING ciphertext",hash,bh,this.clock()).first();
  if(!row)throw new JobError(403,"login_failed");
  return (await this.vault.open(row.ciphertext,"oauth:"+hash+":"+bh)).verifier;
 }
 async create(identity,tokens){
  const sid=random(),hash=await sha256(sid),expires=Math.min(tokens.refresh_expires_at??tokens.expires_at,this.clock()+30*86400);
  if(expires<=this.clock())throw new JobError(403,"login_failed");
  await this.db.batch([this.stmt("INSERT INTO users(id,login) VALUES(?,?) ON CONFLICT(id) DO UPDATE SET login=excluded.login",identity.id,identity.login),this.stmt("INSERT INTO sessions(session_hash,user_id,ciphertext,expires_at) VALUES(?,?,?,?)",hash,identity.id,await this.vault.seal(tokens,"session:"+hash+":"+identity.id),expires)]);
  return {sid,expires};
 }
 async unpack(row){
  if(!row)throw new JobError(401,"authentication_required");
  const context="session:"+row.session_hash+":"+row.user_id;
  let tokens=await this.vault.open(row.ciphertext,context);
  if(row.refresh_lock){
   // A crashed refresh cannot safely replay a possibly consumed rotating token.
   if(row.refresh_started<=this.clock()-120){
    await this.stmt("DELETE FROM sessions WHERE session_hash=? AND refresh_lock=?",row.session_hash,row.refresh_lock).run();
    throw new JobError(401,"authentication_required");
   }
   throw new JobError(503,"refresh_in_progress");
  }
  if(tokens.expires_at<=this.clock()+60&&validToken(tokens.refresh_token)&&tokens.refresh_expires_at>this.clock()){
   const lock=random(),now=this.clock();
   const claim=await this.stmt("UPDATE sessions SET refresh_lock=?,refresh_started=? WHERE session_hash=? AND ciphertext=? AND refresh_lock IS NULL AND expires_at>?",lock,now,row.session_hash,row.ciphertext,now).run();
   if(!claim.meta.changes)throw new JobError(503,"refresh_in_progress");
   try{
    const next=await this.github.refresh(tokens.refresh_token);
    if(!validToken(next.access_token)||next.expires_at<=this.clock()||!validToken(next.refresh_token)||next.refresh_expires_at<=this.clock())throw new JobError(401,"authentication_required");
    const expires=Math.min(row.expires_at,next.refresh_expires_at);
    const result=await this.stmt("UPDATE sessions SET ciphertext=?,expires_at=?,refresh_lock=NULL,refresh_started=NULL WHERE session_hash=? AND refresh_lock=? AND expires_at>?",await this.vault.seal(next,context),expires,row.session_hash,lock,this.clock()).run();
    if(!result.meta.changes)throw new JobError(401,"authentication_required");
    tokens=next;row.expires_at=expires;
   }catch{
    await this.stmt("DELETE FROM sessions WHERE session_hash=? AND refresh_lock=?",row.session_hash,lock).run();
    throw new JobError(401,"authentication_required");
   }
  }
  if(!validToken(tokens.access_token)||tokens.expires_at<=this.clock())throw new JobError(401,"authentication_required");
  return {actor:row.user_id,token:tokens.access_token,hash:row.session_hash,expires:row.expires_at};
 }
 async session(value,bearer=false){
  if(!/^[A-Za-z0-9_-]{43}$/.test(value))throw new JobError(401,"authentication_required");
  const hash=await sha256(value),now=this.clock();
  const row=bearer?await this.stmt("SELECT s.* FROM sessions s JOIN cli_tokens t ON t.session_hash=s.session_hash WHERE t.token_hash=? AND t.expires_at>? AND s.expires_at>?",hash,now,now).first():await this.stmt("SELECT * FROM sessions WHERE session_hash=? AND expires_at>?",hash,now).first();
  return this.unpack(row);
 }
 async actor(actor){requirePositive(actor);return this.unpack(await this.stmt("SELECT * FROM sessions WHERE user_id=? AND expires_at>? ORDER BY expires_at DESC LIMIT 1",actor,this.clock()).first());}
 async cli(session){const token=random();await this.db.batch([this.stmt("DELETE FROM cli_tokens WHERE session_hash=?",session.hash),this.stmt("INSERT INTO cli_tokens SELECT ?,session_hash,expires_at FROM sessions WHERE session_hash=? AND expires_at>?",await sha256(token),session.hash,this.clock())]);return token;}
 async revoke(hash,bearer=false){await this.stmt("DELETE FROM "+(bearer?"cli_tokens WHERE token_hash":"sessions WHERE session_hash")+"=?",hash).run();}
 async prune(){await this.db.batch([this.stmt("DELETE FROM oauth_attempts WHERE expires_at<=?",this.clock()),this.stmt("DELETE FROM sessions WHERE expires_at<=?",this.clock()),this.stmt("DELETE FROM cli_tokens WHERE expires_at<=?",this.clock())]);}
}
