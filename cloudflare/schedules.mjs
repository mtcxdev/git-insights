import {JobError,normalizeOptions,randomId,sha256,nowSeconds,Jobs} from "./jobs.mjs";
export class Schedules{
 constructor(env,clock=nowSeconds){this.db=env.DB;this.jobs=new Jobs(env,clock);this.clock=clock;this.queue=env.SCAN_QUEUE;}
 stmt(sql,...args){return this.db.prepare(sql).bind(...args);}
 async create(actor,w,rid,data,authorize){
  const interval=data.interval_seconds??86400,push=data.on_push??false;
  if(!Number.isSafeInteger(interval)||interval<900||interval>2592000||typeof push!=="boolean")throw new JobError(400,"invalid_schedule");
  const raw=normalizeOptions(data.options??{},"0".repeat(40)),repo=await this.jobs.repository(actor,w,rid,true);
  await authorize(actor,repo.installation_id,rid);
  const id=randomId();
  await this.stmt("INSERT OR IGNORE INTO schedules(id,workspace_id,repository_id,actor,options,interval_seconds,push_enabled,next_at) SELECT ?,?,?,?,?,?,?,? FROM repositories r JOIN members m ON m.workspace_id=r.workspace_id WHERE r.workspace_id=? AND r.repository_id=? AND r.installation_id=? AND m.user_id=? AND m.role IN ('owner','member')",id,w,rid,actor,raw,interval,Number(push),this.clock(),w,rid,repo.installation_id,actor).run();
  const row=await this.stmt("SELECT s.id FROM schedules s JOIN members m ON m.workspace_id=s.workspace_id AND m.user_id=s.actor JOIN repositories r ON r.workspace_id=s.workspace_id AND r.repository_id=s.repository_id WHERE s.workspace_id=? AND s.repository_id=? AND s.actor=? AND s.options=? AND s.enabled=1 AND m.role IN ('owner','member') AND r.installation_id=?",w,rid,actor,raw,repo.installation_id).first();
  if(!row)throw new JobError(409,"schedule_changed");return row.id;
 }
 async list(actor,w,authorize){
  const member=await this.stmt("SELECT role FROM members WHERE workspace_id=? AND user_id=?",w,actor).first();
  if(!member)throw new JobError(404,"resource_unavailable");
  const rows=(await this.stmt("SELECT s.*,r.installation_id FROM schedules s JOIN repositories r ON r.workspace_id=s.workspace_id AND r.repository_id=s.repository_id WHERE s.workspace_id=? ORDER BY s.id LIMIT 100",w).all()).results,out=[];
  for(const row of rows){
   await authorize(actor,row.installation_id,row.repository_id);
   const current=await this.stmt("SELECT s.id,s.repository_id,s.actor,s.options,s.interval_seconds,s.push_enabled,s.next_at,s.enabled,s.last_revision FROM schedules s JOIN members m ON m.workspace_id=s.workspace_id JOIN repositories r ON r.workspace_id=s.workspace_id AND r.repository_id=s.repository_id WHERE s.id=? AND s.workspace_id=? AND m.user_id=? AND r.installation_id=?",row.id,w,actor,row.installation_id).first();
   if(current)out.push({...current,options:JSON.parse(current.options)});
  }return out;
 }
 async disable(actor,w,id,authorize){
  const row=await this.stmt("SELECT * FROM schedules WHERE id=? AND workspace_id=?",id,w).first();
  if(!row)throw new JobError(404,"resource_unavailable");
  const repo=await this.jobs.repository(actor,w,row.repository_id,true);
  if(repo.role!=="owner"&&row.actor!==actor)throw new JobError(404,"resource_unavailable");
  await authorize(actor,repo.installation_id,row.repository_id);
  await this.stmt("UPDATE schedules SET enabled=0,claim_hash=NULL,claim_until=NULL WHERE id=? AND workspace_id=? AND EXISTS(SELECT 1 FROM members m WHERE m.workspace_id=? AND m.user_id=? AND (m.role='owner' OR (m.role='member' AND schedules.actor=?)))",id,w,w,actor,actor).run();
 }
 async claim(){
  const now=this.clock(),lease=randomId(),hash=await sha256(lease);
  await this.stmt("UPDATE schedules SET enabled=0,claim_hash=NULL,claim_until=NULL WHERE enabled=1 AND NOT EXISTS(SELECT 1 FROM members m WHERE m.workspace_id=schedules.workspace_id AND m.user_id=schedules.actor AND m.role IN ('owner','member'))").run();
  const row=await this.stmt("UPDATE schedules SET claim_hash=?,claim_until=? WHERE id=(SELECT id FROM schedules WHERE enabled=1 AND next_at<=? AND (claim_until IS NULL OR claim_until<=?) ORDER BY next_at,id LIMIT 1) RETURNING *",hash,now+120,now,now).first();
  if(!row)return null;
  const repo=await this.jobs.repository(row.actor,row.workspace_id,row.repository_id,true);
  return {...row,installation_id:repo.installation_id,leaseHash:hash};
 }
 async complete(item,revision){
  const old=JSON.parse(item.options),opts={command:old.command,since:old.since,until:old.until,author:old.author,paths:old.paths,group:old.group,limit:old.limit},raw=normalizeOptions(opts,revision);
  const now=this.clock(),id=randomId();
  // Use one atomic batch. An expired/disabled schedule or removed member cannot insert work.
  const guard="s.id=? AND s.enabled=1 AND s.claim_hash=? AND s.claim_until>? AND r.installation_id=? AND m.role IN ('owner','member')";
  const states=["engineering","comprehensive"].includes(opts.command)?"('queued','running')":"('queued','running','succeeded')";
  const exists="NOT EXISTS(SELECT 1 FROM jobs j WHERE j.workspace_id=s.workspace_id AND j.repository_id=s.repository_id AND j.requested_by=s.actor AND j.revision=? AND j.options=? AND j.status IN "+states+")";
  const result=await this.db.batch([
   this.stmt("INSERT OR IGNORE INTO jobs(id,workspace_id,repository_id,requested_by,revision,options,status,created_at,updated_at) SELECT ?,s.workspace_id,s.repository_id,s.actor,?,?,'queued',?,? FROM schedules s JOIN repositories r ON r.workspace_id=s.workspace_id AND r.repository_id=s.repository_id JOIN members m ON m.workspace_id=s.workspace_id AND m.user_id=s.actor WHERE "+guard+" AND "+exists,id,revision,raw,now,now,item.id,item.leaseHash,now,item.installation_id,revision,raw),
   this.stmt("UPDATE schedules SET last_revision=?,next_at=?+interval_seconds,claim_hash=NULL,claim_until=NULL WHERE id=? AND enabled=1 AND claim_hash=? AND claim_until>? AND EXISTS(SELECT 1 FROM members m WHERE m.workspace_id=schedules.workspace_id AND m.user_id=schedules.actor AND m.role IN ('owner','member')) AND EXISTS(SELECT 1 FROM repositories r WHERE r.workspace_id=schedules.workspace_id AND r.repository_id=schedules.repository_id AND r.installation_id=?)",revision,now,item.id,item.leaseHash,now,item.installation_id)
  ]);
  if(result[0].meta.changes){try{await this.queue.send({job_id:id});}catch{}}
  return result[0].meta.changes?id:null;
 }
 async tick(sessions,github,limit=5){
  if(!Number.isSafeInteger(limit)||limit<1||limit>20)throw new JobError(400,"invalid_batch");
  for(let i=0;i<limit;i++){
   const item=await this.claim();if(!item)break;
   try{
    const session=await sessions.actor(item.actor),repo=await github.authorize(session.token,item.actor,item.installation_id,item.repository_id);
    await this.complete(item,await github.revision(session.token,repo));
   }catch(error){
    const denied=error instanceof JobError&&[401,403,404].includes(error.status);
    await this.stmt("UPDATE schedules SET enabled=CASE WHEN ?=1 THEN 0 ELSE enabled END,next_at=?,claim_hash=NULL,claim_until=NULL WHERE id=? AND claim_hash=?",Number(denied),this.clock()+300,item.id,item.leaseHash).run();
   }
  }
 }
}
