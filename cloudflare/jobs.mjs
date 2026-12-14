// D1/R2 primitives. No native Git or GitHub private key in this module.
// All actors must be derived from an authenticated service, never client input.
const ID=/^[a-f0-9]{32}$/;
const SHA=/^[a-f0-9]{40}$/;
const COMMANDS=new Set(["overview","contributors","activity","churn","hotspots","health","engineering","comprehensive"]);
const MAX_REPORT=16*1024*1024;
const encoder=new TextEncoder();
export const nowSeconds=()=>Math.floor(Date.now()/1000);
export const randomId=()=>crypto.randomUUID().replaceAll("-","");
export async function sha256(value) {
  const bytes=typeof value==="string"?encoder.encode(value):value;
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",bytes)),x=>x.toString(16).padStart(2,"0")).join("");
}
export class JobError extends Error {
  constructor(status,code){super(code);this.status=status;this.code=code;}
}
function requireId(value){if(typeof value!=="string"||!ID.test(value))throw new JobError(400,"invalid_id");return value;}
function positive(value){if(!Number.isSafeInteger(value)||value<=0)throw new JobError(400,"invalid_id");return value;}
export function normalizeOptions(value,revision){
  if(typeof revision!=="string"||!SHA.test(revision)||!value||typeof value!=="object"||Array.isArray(value))throw new JobError(400,"invalid_options");
  const allowed=new Set(["command","since","until","author","paths","group","limit"]);
  if(Object.keys(value).some(k=>!allowed.has(k)))throw new JobError(400,"invalid_options");
  const command=value.command??"overview",group=value.group??"month";
  if(!COMMANDS.has(command)||!["day","week","month"].includes(group))throw new JobError(400,"invalid_options");
  const iso=v=>v===null||v===undefined?null:typeof v==="string"&&/^\d{4}-\d{2}-\d{2}$/.test(v)&&Number.isFinite(Date.parse(v))&&new Date(v).toISOString().slice(0,10)===v?v:(()=>{throw new JobError(400,"invalid_date")})();
  const since=iso(value.since),until=iso(value.until);
  if(since&&until&&since>until)throw new JobError(400,"invalid_date");
  const author=value.author??null,limit=value.limit??null;
  if(author!==null&&(typeof author!=="string"||!author.trim()||author.length>256))throw new JobError(400,"invalid_author");
  if(limit!==null&&(!Number.isSafeInteger(limit)||limit<1||limit>100000))throw new JobError(400,"invalid_limit");
  const paths=value.paths??[];
  if(!Array.isArray(paths)||paths.length>100||paths.some(p=>typeof p!=="string"||!p||p.includes("\0")||p.startsWith("/")||/^[a-z]:/i.test(p)||p.split("/").includes("..")))throw new JobError(400,"invalid_path");
  const normalized=[...new Set(paths.map(p=>p.split("/").filter(s=>s&&s!==".").join("/")||"."))];
  if(["engineering","comprehensive"].includes(command)&&(author!==null||normalized.length))throw new JobError(400,"invalid_options");
  const result={all_refs:false,author,base:null,command,group,limit,paths:normalized,revision,since,stale_days:90,until};
  const raw=JSON.stringify(result);
  if(encoder.encode(raw).length>16384)throw new JobError(400,"invalid_options");
  return raw;
}
const CORE_SECTIONS=["overview","contributors","activity","churn","hotspots","health","engineering"];
const STATIC_SECTIONS=["architecture","technology","dependencies","documentation","testing","infrastructure","code_quality","security"];
const object=v=>!!v&&typeof v==="object"&&!Array.isArray(v);
// Scanner evidence must never contain a trusted AI narrative.
export function validEvidenceShape(report){
 if(!object(report)||Object.hasOwn(report,"interpretation"))return false;
 const stack=[[report,0]];let nodes=0;
 while(stack.length){
  const [v,depth]=stack.pop();if(++nodes>80000||depth>12)return false;
  if(v===null||typeof v==="boolean")continue;
  if(typeof v==="number"){if(!Number.isFinite(v))return false;continue;}
  if(typeof v==="string"){if(v.length>8192)return false;continue;}
  if(Array.isArray(v)){if(v.length>5000)return false;for(const x of v)stack.push([x,depth+1]);continue;}
  if(!object(v))return false;
  const entries=Object.entries(v);if(entries.length>128)return false;
  for(const [k,x] of entries){if(k.length>256||["__proto__","constructor","prototype"].includes(k))return false;stack.push([x,depth+1]);}
 }
 return true;
}
export function validComprehensive(report,revision,repository){
  if(!validEvidenceShape(report)||report.schema_version!==2||report.command!=="comprehensive"||report.scope?.resolved_revision!==revision||typeof report.shallow!=="boolean"||report.context?.github_metadata?.repository_id!==repository)return false;
  const sections=report.result?.sections,coverage=report.result?.coverage;
  if(!object(sections)||![CORE_SECTIONS.length,CORE_SECTIONS.length+STATIC_SECTIONS.length].includes(Object.keys(sections).length)||!object(coverage)||coverage.scope!=="reachable_history_at_revision"||!["complete","partial"].includes(coverage.status))return false;
  const names=Object.keys(sections).length===CORE_SECTIONS.length?CORE_SECTIONS:[...CORE_SECTIONS,...STATIC_SECTIONS];
  for(const name of names){
    const s=sections[name];
    if(!object(s)||s.evidence_id!=="git-insights:"+name||s.source!==(name==="engineering"?"github_api":STATIC_SECTIONS.includes(name)?"git_tree":"git")||!["complete","partial","unavailable","not_applicable"].includes(s.status)||typeof s.observed_at!=="string"||!Object.hasOwn(s,"metrics"))return false;
    if(["complete","partial"].includes(s.status)&&!object(s.metrics))return false;
    if(["contributors","activity","churn","hotspots"].includes(name)&&object(s.metrics)){
      const {rows,total_rows,returned_rows}=s.metrics;
      if(!Array.isArray(rows)||rows.length>100||!rows.every(object)||!Number.isSafeInteger(total_rows)||returned_rows!==rows.length||total_rows<returned_rows||(s.status==="complete"&&total_rows!==returned_rows))return false;
    }
  }
  return (coverage.status==="complete")===Object.values(sections).every(s=>s.status==="complete");
}
export class Jobs {
  constructor(env,clock=nowSeconds){this.db=env.DB;this.bucket=env.REPORTS;this.queue=env.SCAN_QUEUE;this.clock=clock;}
  stmt(sql,...args){return this.db.prepare(sql).bind(...args);}
  async repository(actor,workspace,repository,write=false){
    positive(actor);requireId(workspace);positive(repository);
    const row=await this.stmt("SELECT r.*,m.role FROM repositories r JOIN members m ON m.workspace_id=r.workspace_id WHERE r.workspace_id=? AND r.repository_id=? AND m.user_id=?",workspace,repository,actor).first();
    if(!row||write&&row.role==="viewer")throw new JobError(404,"resource_unavailable");
    return row;
  }
  async submit(actor,workspace,repository,revision,options,authorize){
    const raw=normalizeOptions(options,revision);
    const repo=await this.repository(actor,workspace,repository,true);
    await authorize(actor,repo.installation_id,repository);
    const id=randomId(),now=this.clock();
    // Atomic conditional insert plus partial unique index. Recheck membership and installation.
    try{await this.stmt("INSERT OR IGNORE INTO jobs(id,workspace_id,repository_id,requested_by,revision,options,status,created_at,updated_at) SELECT ?,?,?,?,?,?,'queued',?,? FROM repositories r JOIN members m ON m.workspace_id=r.workspace_id WHERE r.workspace_id=? AND r.repository_id=? AND r.installation_id=? AND m.user_id=? AND m.role IN ('owner','member')",id,workspace,repository,actor,revision,raw,now,now,workspace,repository,repo.installation_id,actor).run();}catch(error){if(String(error?.message).includes("queue_capacity"))throw new JobError(429,"queue_capacity");throw error;}
    const row=await this.stmt("SELECT j.id FROM jobs j JOIN members m ON m.workspace_id=j.workspace_id AND m.user_id=? JOIN repositories r ON r.workspace_id=j.workspace_id AND r.repository_id=j.repository_id WHERE j.workspace_id=? AND j.repository_id=? AND r.installation_id=? AND j.requested_by=? AND j.revision=? AND j.options=? AND j.status IN ('queued','running') AND m.role IN ('owner','member')",actor,workspace,repository,repo.installation_id,actor,revision,raw).first();
    if(!row)throw new JobError(409,"submission_changed");
    // D1 is the source of truth. A cron recovery pass retries lost notifications.
    try{await this.queue.send({job_id:row.id});}catch{/* recovered by cron */}
    return row.id;
  }
  async ready(id){
    requireId(id);
    await this.stmt("UPDATE jobs SET dispatch_ready=1 WHERE id=? AND status='queued' AND not_before<=?",id,this.clock()).run();
  }
  async recover(){
    const now=this.clock();
    await this.stmt("UPDATE jobs SET status='failed',error_code='lease_expired',lease_hash=NULL,lease_until=NULL,updated_at=? WHERE status='running' AND lease_until<=?",now,now).run();
    await this.stmt("UPDATE jobs SET status='failed',error_code='queue_expired',updated_at=? WHERE status='queued' AND created_at<=?",now,now-86400).run();
    await this.stmt("DELETE FROM jobs WHERE id IN (SELECT id FROM jobs WHERE status IN ('succeeded','failed','cancelled') AND updated_at<=? ORDER BY updated_at,id LIMIT 100)",now-30*86400).run();
    const rows=await this.stmt("SELECT id FROM jobs WHERE status='queued' AND dispatch_ready=0 AND not_before<=? ORDER BY created_at,id LIMIT 50",now).all();
    for(const row of rows.results)await this.queue.send({job_id:row.id});
  }
  async claim(){
    const lease=randomId()+randomId(),hash=await sha256(lease),now=this.clock();
    const row=await this.stmt("UPDATE jobs SET status='running',attempts=attempts+1,lease_hash=?,lease_until=?,updated_at=?,dispatch_ready=0 WHERE id=(SELECT j.id FROM jobs j JOIN members m ON m.workspace_id=j.workspace_id AND m.user_id=j.requested_by WHERE j.status='queued' AND j.dispatch_ready=1 AND j.not_before<=? AND m.role IN ('owner','member') AND (SELECT count(*) FROM jobs a WHERE a.workspace_id=j.workspace_id AND a.status='running')<2 AND NOT EXISTS (SELECT 1 FROM jobs a WHERE a.workspace_id=j.workspace_id AND a.repository_id=j.repository_id AND a.status='running') ORDER BY j.created_at,j.id LIMIT 1) AND status='queued' RETURNING *",hash,now+600,now,now).first();
    if(!row)return null;
    const repo=await this.repository(row.requested_by,row.workspace_id,row.repository_id,true);
    return {id:row.id,workspace_id:row.workspace_id,repository_id:row.repository_id,installation_id:repo.installation_id,requested_by:row.requested_by,revision:row.revision,options:JSON.parse(row.options),lease,attempts:row.attempts};
  }
  async leased(id,lease){
    requireId(id);
    if(typeof lease!=="string"||!/^[a-f0-9]{64}$/.test(lease))throw new JobError(404,"lease_unavailable");
    const row=await this.stmt("SELECT j.*,r.installation_id FROM jobs j JOIN repositories r ON r.workspace_id=j.workspace_id AND r.repository_id=j.repository_id JOIN members m ON m.workspace_id=j.workspace_id AND m.user_id=j.requested_by WHERE j.id=? AND j.status='running' AND j.lease_hash=? AND j.lease_until>? AND m.role IN ('owner','member')",id,await sha256(lease),this.clock()).first();
    if(!row)throw new JobError(404,"lease_unavailable");
    return row;
  }
  async fail(id,lease,retry=false){
    const row=await this.leased(id,lease),now=this.clock(),again=retry&&row.attempts<3;
    const result=await this.stmt("UPDATE jobs SET status=?,error_code=?,not_before=?,lease_hash=NULL,lease_until=NULL,dispatch_ready=0,updated_at=? WHERE id=? AND status='running' AND lease_hash=? AND lease_until>?",again?"queued":"failed",again?null:"scan_failed",again?now+Math.min(300,30*2**row.attempts):now,now,id,row.lease_hash,now).run();
    if(!result.meta.changes)throw new JobError(409,"lease_changed");
  }
  async publish(id,lease,report,authorize){
    const row=await this.leased(id,lease);
    const command=JSON.parse(row.options).command;
    if(command==="comprehensive"?!validComprehensive(report,row.revision,row.repository_id):(!report||report.schema_version!==1||report.command!==command||report.scope?.resolved_revision!==row.revision||typeof report.shallow!=="boolean"||!report.result||typeof report.result!=="object"))throw new JobError(400,"invalid_report");
    const bytes=encoder.encode(JSON.stringify(report));
    if(bytes.length>MAX_REPORT)throw new JobError(413,"report_too_large");
    await authorize(row.requested_by,row.installation_id,row.repository_id);
    const digest=await sha256(bytes),key="reports/"+row.workspace_id+"/"+id+"/"+randomId()+".json";
    await this.bucket.put(key,bytes,{httpMetadata:{contentType:"application/json"}});
    const now=this.clock();
    // Publish only under the still-live lease and current membership. The batch is atomic.
    // If a batch response is ambiguous, leave the unreferenced object for the orphan sweep.
    const result=await this.db.batch([
      this.stmt("INSERT INTO reports(job_id,object_key,sha256,byte_length,created_at) SELECT j.id,?,?,?,? FROM jobs j JOIN repositories r ON r.workspace_id=j.workspace_id AND r.repository_id=j.repository_id JOIN members m ON m.workspace_id=j.workspace_id AND m.user_id=j.requested_by WHERE j.id=? AND j.status='running' AND j.lease_hash=? AND j.lease_until>? AND r.installation_id=? AND m.role IN ('owner','member')",key,digest,bytes.length,now,id,row.lease_hash,now,row.installation_id),
      this.stmt("UPDATE jobs SET status='succeeded',lease_hash=NULL,lease_until=NULL,updated_at=? WHERE id=? AND status='running' AND EXISTS (SELECT 1 FROM reports WHERE job_id=? AND object_key=?)",now,id,id,key)
    ]);
    if(!result[0].meta.changes){await this.bucket.delete(key);throw new JobError(409,"lease_changed");}
    return {ok:true};
  }
  async report(actor,workspace,id,authorize){
    requireId(workspace);requireId(id);positive(actor);
    const query="SELECT p.*,j.repository_id,r.installation_id FROM reports p JOIN jobs j ON j.id=p.job_id JOIN repositories r ON r.workspace_id=j.workspace_id AND r.repository_id=j.repository_id JOIN members m ON m.workspace_id=j.workspace_id WHERE j.workspace_id=? AND j.id=? AND j.status='succeeded' AND m.user_id=?";
    const row=await this.stmt(query,workspace,id,actor).first();
    if(!row)throw new JobError(404,"resource_unavailable");
    await authorize(actor,row.installation_id,row.repository_id);
    const object=await this.bucket.get(row.object_key);
    if(!object||object.size!==row.byte_length||object.size>MAX_REPORT)throw new JobError(503,"report_unavailable");
    const bytes=await object.arrayBuffer();
    if(await sha256(bytes)!==row.sha256)throw new JobError(503,"report_unavailable");
    const current=await this.stmt(query,workspace,id,actor).first();
    if(!current||current.object_key!==row.object_key||current.installation_id!==row.installation_id)throw new JobError(404,"resource_unavailable");
    return bytes;
  }
  async garbageCollect(){
    const rows=await this.stmt("SELECT object_key FROM report_gc ORDER BY queued_at LIMIT 50").all();
    for(const row of rows.results){
      await this.bucket.delete(row.object_key);
      await this.stmt("DELETE FROM report_gc WHERE object_key=?",row.object_key).run();
    }
    // Rotate a bounded prefix listing across invocations. Never delete an upload
    // that could still be published under a live lease.
    const checkpoint=await this.stmt("SELECT value FROM maintenance WHERE name='r2_cursor'").first();
    const listing=await this.bucket.list({prefix:"reports/",limit:50,...(checkpoint?.value?{cursor:checkpoint.value}:{})});
    for(const object of listing.objects){
      if(object.uploaded.getTime()>=(this.clock()-86400)*1000)continue;
      const ref=await this.stmt("SELECT 1 FROM reports WHERE object_key=?",object.key).first();
      if(!ref)await this.bucket.delete(object.key);
    }
    await this.stmt("INSERT INTO maintenance(name,value) VALUES('r2_cursor',?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",listing.truncated?listing.cursor:"").run();
  }
}
