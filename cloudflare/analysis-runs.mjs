// Durable, creator-scoped analysis runs. No credentials or repository contents in this table.
import {Jobs,JobError,normalizeOptions,randomId,sha256,nowSeconds} from "./jobs.mjs";
const ID=/^[a-f0-9]{32}$/, SHA=/^[a-f0-9]{40}$/;
const MAX_REPOSITORIES=100, DAY=86400;
const positive=n=>Number.isSafeInteger(n)&&n>0;
const denied=e=>e instanceof JobError&&[401,403,404].includes(e.status);
const validId=id=>typeof id==="string"&&ID.test(id);
export function normalizeSelection(data){
 if(!data||typeof data!=="object"||Array.isArray(data)||Object.keys(data).some(k=>!["mode","repository_ids","request_key"].includes(k))||!validId(data.request_key))throw new JobError(400,"invalid_analysis");
 const mode=data.mode,ids=data.repository_ids;
 if(mode==="all"){if(ids!==undefined)throw new JobError(400,"invalid_analysis");return {mode,request_key:data.request_key};}
 if(!["single","selected"].includes(mode)||!Array.isArray(ids)||!ids.length||ids.length>MAX_REPOSITORIES||ids.some(x=>!positive(x))||new Set(ids).size!==ids.length||mode==="single"&&ids.length!==1)throw new JobError(400,"invalid_analysis");
 return {mode,repository_ids:[...ids].sort((a,b)=>a-b),request_key:data.request_key};
}
function itemStatus(row){
 if(row.state==="dispatched")return row.job_status??"unavailable";
 return row.state;
}
export function summarize(items,cancelled=false){
 const counts={pending:0,resolving:0,queued:0,running:0,succeeded:0,failed:0,cancelled:0,unavailable:0};
 for(const item of items)counts[itemStatus(item)]++;
 const active=counts.pending+counts.resolving+counts.queued+counts.running;
 const status=active?"in_progress":cancelled?"cancelled":counts.succeeded===items.length&&items.length?"completed":counts.succeeded?"partial":counts.cancelled===items.length&&items.length?"cancelled":"failed";
 return {status,total:items.length,counts};
}
export class AnalysisRuns{
 constructor(env,clock=nowSeconds){this.db=env.DB;this.jobs=new Jobs(env,clock);this.queue=env.SCAN_QUEUE;this.clock=clock;}
 stmt(sql,...args){return this.db.prepare(sql).bind(...args);}
 async member(actor,w,write=false){
  if(!positive(actor)||!validId(w))throw new JobError(400,"invalid_id");
  const m=await this.stmt("SELECT role FROM members WHERE workspace_id=? AND user_id=?",w,actor).first();
  if(!m||write&&!["owner","member"].includes(m.role))throw new JobError(404,"resource_unavailable");
  return m;
 }
 async owned(actor,w,id,write=false){
  await this.member(actor,w,write);
  if(!validId(id))throw new JobError(400,"invalid_id");
  const row=await this.stmt("SELECT * FROM analysis_runs WHERE id=? AND workspace_id=? AND actor=?",id,w,actor).first();
  if(!row)throw new JobError(404,"resource_unavailable");
  return row;
 }
 async create(actor,w,data){
  await this.member(actor,w,true);
  const selection=normalizeSelection(data);
  const hash=await sha256(JSON.stringify(selection));
  const lookup=()=>this.stmt("SELECT id,request_hash FROM analysis_runs WHERE workspace_id=? AND actor=? AND request_key=?",w,actor,selection.request_key).first();
  const existing=await lookup();
  if(existing){if(existing.request_hash!==hash)throw new JobError(409,"idempotency_conflict");return existing.id;}
  // Freeze connected repository IDs and installation IDs, but resolve each SHA
  // in its independently authorized dispatch step. Do not fan out GitHub calls here.
  const all=(await this.stmt("SELECT repository_id,installation_id FROM repositories WHERE workspace_id=? ORDER BY repository_id LIMIT 101",w).all()).results;
  const rows=selection.mode==="all"?all:all.filter(r=>selection.repository_ids.includes(r.repository_id));
  if(!rows.length||rows.length>MAX_REPOSITORIES||selection.mode!=="all"&&rows.length!==selection.repository_ids.length)throw new JobError(400,"invalid_selection");
  const snapshot=JSON.stringify(rows);
  const id=randomId(),now=this.clock();
  // Recheck the entire frozen selection under the transaction. No partial inserts.
  try{
   const statements=[
    this.stmt("INSERT OR IGNORE INTO analysis_runs(id,workspace_id,actor,request_key,request_hash,created_at,expires_at) SELECT ?,?,?,?,?,?,? FROM members m WHERE m.workspace_id=? AND m.user_id=? AND m.role IN ('owner','member') AND (SELECT count(*) FROM json_each(?) x JOIN repositories r ON r.workspace_id=m.workspace_id AND r.repository_id=json_extract(x.value,'$.repository_id') AND r.installation_id=json_extract(x.value,'$.installation_id'))=?",id,w,actor,selection.request_key,hash,now,now+DAY,w,actor,snapshot,rows.length),
    this.stmt("INSERT INTO analysis_items(run_id,repository_id,installation_id,position,next_at) SELECT a.id,json_extract(x.value,'$.repository_id'),json_extract(x.value,'$.installation_id'),CAST(x.key AS INTEGER),? FROM analysis_runs a,json_each(?) x WHERE a.id=?",now,snapshot,id)
   ];
   await this.db.batch(statements);
  }catch(e){if(String(e?.message).includes("analysis_capacity"))throw new JobError(429,"analysis_capacity");throw e;}
  const created=await lookup();
  if(!created)throw new JobError(409,"selection_changed");
  if(created.request_hash!==hash)throw new JobError(409,"idempotency_conflict");
  return created.id;
 }
 async items(id){
  return (await this.stmt("SELECT i.*,j.status AS job_status,j.error_code AS job_error FROM analysis_items i LEFT JOIN jobs j ON j.id=i.job_id WHERE i.run_id=? ORDER BY i.position",id).all()).results;
 }
 async list(actor,w){
  await this.member(actor,w);
  const rows=(await this.stmt("SELECT id,created_at,expires_at,cancelled_at FROM analysis_runs WHERE workspace_id=? AND actor=? ORDER BY created_at DESC,id LIMIT 30",w,actor).all()).results;
  // List deliberately contains no repository names, IDs or results.
  const out=[];
  for(const row of rows)out.push({...row,...summarize(await this.items(row.id),row.cancelled_at!==null)});
  await this.member(actor,w);
  return out;
 }
 async detail(actor,w,id,authorize){
  const run=await this.owned(actor,w,id),rows=await this.items(id),visible=[];
  for(const row of rows){
   try{
    const repo=await this.jobs.repository(actor,w,row.repository_id);
    if(repo.installation_id!==row.installation_id)throw new JobError(404,"resource_unavailable");
    const verified=await authorize(actor,row.installation_id,row.repository_id);
    // Recheck local connection after the external permission call.
    if((await this.jobs.repository(actor,w,row.repository_id)).installation_id!==row.installation_id)throw new JobError(404,"resource_unavailable");
    visible.push({position:row.position,repository_id:row.repository_id,full_name:verified.full_name,revision:row.revision,job_id:row.job_id,status:itemStatus(row),error_code:row.job_error??row.error_code});
   }catch(e){if(!denied(e))throw e;visible.push({position:row.position,status:"unavailable",error_code:"repository_unavailable"});}
  }
  await this.owned(actor,w,id);
  // Report only authorized child results; unavailable positions do not leak IDs.
  const summary=summarize(visible.map(x=>({state:x.status})),run.cancelled_at!==null);
  return {id,created_at:run.created_at,expires_at:run.expires_at,...summary,items:visible};
 }
 async cancel(actor,w,id){
  await this.owned(actor,w,id,true);
  const now=this.clock(),guard="EXISTS(SELECT 1 FROM analysis_runs a JOIN members m ON m.workspace_id=a.workspace_id AND m.user_id=a.actor WHERE a.id=? AND a.workspace_id=? AND a.actor=? AND m.role IN ('owner','member'))";
  await this.db.batch([
   this.stmt("UPDATE analysis_runs SET cancelled_at=COALESCE(cancelled_at,?) WHERE id=? AND workspace_id=? AND actor=? AND "+guard,now,id,w,actor,id,w,actor),
   this.stmt("UPDATE analysis_items SET state='cancelled',claim_hash=NULL,claim_until=NULL,error_code='cancelled' WHERE run_id=? AND state IN ('pending','resolving') AND "+guard,id,id,w,actor),
   this.stmt("UPDATE jobs SET status='cancelled',lease_hash=NULL,lease_until=NULL,updated_at=? WHERE workspace_id=? AND requested_by=? AND status IN ('queued','running') AND id IN (SELECT job_id FROM analysis_items WHERE run_id=?) AND "+guard,now,w,actor,id,id,w,actor)
  ]);
  await this.owned(actor,w,id,true);
 }
 async retry(actor,w,id,requestKey,authorize){
  const original=await this.detail(actor,w,id,authorize);
  const ids=original.items.filter(i=>["failed","cancelled","unavailable"].includes(i.status)&&positive(i.repository_id)).map(i=>i.repository_id);
  if(!ids.length)throw new JobError(409,"nothing_to_retry");
  // A retry is a new run, with newly authorized and newly pinned snapshots.
  return this.create(actor,w,{mode:"selected",repository_ids:ids,request_key:requestKey});
 }
 async claim(){
  const now=this.clock(),hash=randomId();
  const row=await this.stmt("UPDATE analysis_items SET state='resolving',claim_hash=?,claim_until=?,attempts=attempts+1 WHERE rowid=(SELECT i.rowid FROM analysis_items i JOIN analysis_runs a ON a.id=i.run_id JOIN members m ON m.workspace_id=a.workspace_id AND m.user_id=a.actor WHERE i.state IN ('pending','resolving') AND i.next_at<=? AND (i.claim_until IS NULL OR i.claim_until<=?) AND a.cancelled_at IS NULL AND a.expires_at>? AND m.role IN ('owner','member') ORDER BY i.next_at,a.created_at,i.position LIMIT 1) RETURNING *",hash,now+120,now,now,now).first();
  if(!row)return null;
  const run=await this.stmt("SELECT workspace_id,actor FROM analysis_runs WHERE id=?",row.run_id).first();
  return run?{...row,...run}:null;
 }
 async defer(item,error,retry){
  const now=this.clock();
  await this.stmt("UPDATE analysis_items SET state=?,error_code=?,claim_hash=NULL,claim_until=NULL,next_at=? WHERE run_id=? AND repository_id=? AND state='resolving' AND claim_hash=?",retry?"pending":"failed",error,now+60,item.run_id,item.repository_id,item.claim_hash).run();
 }
 async dispatch(item,resolve){
  // Resolve only from a currently authorized actor and connection, never a client URL.
  const repo=await this.jobs.repository(item.actor,item.workspace_id,item.repository_id,true);
  if(repo.installation_id!==item.installation_id)throw new JobError(404,"repository_unavailable");
  const revision=await resolve(item.actor,item.installation_id,item.repository_id,item.revision);
  if(!SHA.test(revision)||item.revision&&item.revision!==revision)throw new JobError(502,"revision_unavailable");
  const now=this.clock(),job=randomId(),raw=normalizeOptions({command:"comprehensive"},revision);
  // Pin the first verified revision even when the job queue is full.
  const pinned=await this.stmt("UPDATE analysis_items SET revision=? WHERE run_id=? AND repository_id=? AND state='resolving' AND claim_hash=? AND claim_until>? AND (revision IS NULL OR revision=?)",revision,item.run_id,item.repository_id,item.claim_hash,now,revision).run();
  if(!pinned.meta.changes)return;
  const guard="i.run_id=? AND i.repository_id=? AND i.state='resolving' AND i.claim_hash=? AND i.claim_until>? AND a.cancelled_at IS NULL AND a.expires_at>? AND m.role IN ('owner','member') AND r.installation_id=i.installation_id AND i.revision=?";
  try{
   const res=await this.db.batch([
    this.stmt("INSERT OR IGNORE INTO jobs(id,workspace_id,repository_id,requested_by,revision,options,status,created_at,updated_at) SELECT ?,a.workspace_id,i.repository_id,a.actor,i.revision,?,'queued',?,? FROM analysis_items i JOIN analysis_runs a ON a.id=i.run_id JOIN members m ON m.workspace_id=a.workspace_id AND m.user_id=a.actor JOIN repositories r ON r.workspace_id=a.workspace_id AND r.repository_id=i.repository_id WHERE "+guard,job,raw,now,now,item.run_id,item.repository_id,item.claim_hash,now,now,revision),
    this.stmt("UPDATE analysis_items SET state='dispatched',job_id=?,claim_hash=NULL,claim_until=NULL,error_code=NULL WHERE run_id=? AND repository_id=? AND state='resolving' AND claim_hash=? AND EXISTS(SELECT 1 FROM jobs WHERE id=?)",job,item.run_id,item.repository_id,item.claim_hash,job)
   ]);
   if(res[1].meta.changes){try{await this.queue.send({job_id:job});}catch{}return;}
   // Existing equivalent active job belongs to another request. Wait rather
   // than linking to it, so cancelling this run cannot cancel unrelated work.
   await this.defer(item,"waiting_for_capacity",true);
  }catch(e){
   if(String(e?.message).includes("queue_capacity")){await this.defer(item,"waiting_for_capacity",true);return;}
   throw e;
  }
 }
 async tick(resolve,limit=1){
  if(!Number.isInteger(limit)||limit<1||limit>3)throw new JobError(400,"invalid_batch");
  const now=this.clock();
  await this.stmt("UPDATE analysis_items SET state='failed',error_code='analysis_expired',claim_hash=NULL,claim_until=NULL WHERE state IN ('pending','resolving') AND EXISTS(SELECT 1 FROM analysis_runs a WHERE a.id=analysis_items.run_id AND a.expires_at<=?)",now).run();
  await this.stmt("DELETE FROM analysis_runs WHERE id IN (SELECT id FROM analysis_runs WHERE created_at<=? ORDER BY created_at LIMIT 50)",now-30*DAY).run();
  for(let i=0;i<limit;i++){
   const item=await this.claim();if(!item)break;
   try{await this.dispatch(item,resolve);}
   catch(e){await this.defer(item,denied(e)?"repository_unavailable":"resolution_unavailable",!denied(e)&&item.attempts<3);}
  }
 }
}
