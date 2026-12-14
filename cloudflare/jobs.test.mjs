import {test} from "node:test";
import assert from "node:assert/strict";
import {DatabaseSync} from "node:sqlite";
import {readFileSync} from "node:fs";
import {Jobs,normalizeOptions,JobError} from "./jobs.mjs";
import worker from "./native.mjs";

function fixture(){
  const db=new DatabaseSync(":memory:");
  db.exec("PRAGMA foreign_keys=ON");
  for(const name of ["0001_initial.sql","0002_dispatch.sql","0003_refresh.sql","0004_capacity.sql","0005_api_budget.sql","0006_hosted_limits.sql","0007_analysis_runs.sql","0008_interpretations.sql"])db.exec(readFileSync(new URL("./migrations/"+name,import.meta.url),"utf8"));
  const w="a".repeat(32),other="b".repeat(32),sha="c".repeat(40);
  db.exec("INSERT INTO users VALUES(1,'owner'),(2,'other'); INSERT INTO workspaces VALUES('"+w+"','Team',0),('"+other+"','Other',0); INSERT INTO members VALUES('"+w+"',1,'owner'),('"+other+"',2,'owner'); INSERT INTO repositories VALUES('"+w+"',8,7,'owner/repo',1);");
  function bind(sql,args=[]){
    return {bind:(...values)=>bind(sql,values),first:async()=>db.prepare(sql).get(...args)??null,all:async()=>({results:db.prepare(sql).all(...args)}),run:async()=>({meta:{changes:Number(db.prepare(sql).run(...args).changes)}}),sql,args};
  }
  const DB={prepare:sql=>bind(sql),batch:async statements=>{db.exec("BEGIN");try{const rows=statements.map(s=>({meta:{changes:Number(db.prepare(s.sql).run(...s.args).changes)}}));db.exec("COMMIT");return rows;}catch(e){db.exec("ROLLBACK");throw e;}}};
  const objects=new Map(),messages=[];
  let now=1000;
  const REPORTS={put:async(k,v)=>objects.set(k,{bytes:v,uploaded:new Date(now*1000)}),get:async k=>{const o=objects.get(k);return o?{size:o.bytes.length,arrayBuffer:async()=>o.bytes.slice().buffer}:null;},delete:async k=>objects.delete(k),list:async()=>({objects:[...objects].map(([key,o])=>({key,uploaded:o.uploaded})),truncated:false})};
  const SCAN_QUEUE={send:async m=>messages.push(m)};
  const env={DB,REPORTS,SCAN_QUEUE,RUNNER_SECRET:"r".repeat(40),SERVICE_SECRET:"s".repeat(40)};
  const jobs=new Jobs(env,()=>now),authorize=async(actor,iid,rid)=>{assert.deepEqual([actor,iid,rid],[1,7,8]);};
  const submit=()=>jobs.submit(1,w,8,sha,{},authorize);
  const report={schema_version:1,command:"overview",scope:{resolved_revision:sha},shallow:false,result:{commits:1}};
  return {db,w,other,sha,env,jobs,objects,messages,authorize,submit,report,advance:n=>now+=n};
}
test("normalize filters and reject unsupported scope",()=>{
  const value=JSON.parse(normalizeOptions({paths:["./src//a","src/a"]},"a".repeat(40)));
  assert.deepEqual(value.paths,["src/a"]);
  for(const options of [{all_refs:true},{command:"refs"},{since:"2026-02-30"},{paths:["../x"]},{command:"engineering",author:"a"}])assert.throws(()=>normalizeOptions(options,"a".repeat(40)),JobError);
});
test("deduplication and atomic lease claim",async()=>{
  const f=fixture(),id=await f.submit();
  assert.equal(await f.submit(),id);
  assert.equal(await f.jobs.claim(),null);
  await f.jobs.ready(id);
  const claimed=await f.jobs.claim();
  assert.equal(claimed.id,id);assert.equal(claimed.attempts,1);
  assert.equal(await f.jobs.claim(),null);
});
test("lost queue notification recovers from durable D1 state",async()=>{
  const f=fixture(),id=await f.submit();f.messages.length=0;
  await f.jobs.recover();assert.deepEqual(f.messages,[{job_id:id}]);
});
test("private report publish/read, tenant check and garbage collection",async()=>{
  const f=fixture(),id=await f.submit();await f.jobs.ready(id);const c=await f.jobs.claim();
  await f.jobs.publish(id,c.lease,f.report,f.authorize);
  assert.equal(f.objects.size,1);
  assert.deepEqual(JSON.parse(new TextDecoder().decode(await f.jobs.report(1,f.w,id,f.authorize))),f.report);
  await assert.rejects(f.jobs.report(2,f.other,id,async()=>{}),JobError);
  f.db.prepare("DELETE FROM repositories WHERE workspace_id=?").run(f.w);
  await assert.rejects(f.jobs.report(1,f.w,id,f.authorize),JobError);
  await f.jobs.garbageCollect();assert.equal(f.objects.size,0);
});
test("revoked membership cannot publish",async()=>{
  const f=fixture(),id=await f.submit();await f.jobs.ready(id);const c=await f.jobs.claim();
  await assert.rejects(f.jobs.publish(id,c.lease,f.report,async()=>{f.db.prepare("DELETE FROM members WHERE workspace_id=?").run(f.w);}),JobError);
  assert.equal(f.objects.size,0);
});
test("retry delay and stale lease rejection",async()=>{
  const f=fixture(),id=await f.submit();await f.jobs.ready(id);const c=await f.jobs.claim();
  await f.jobs.fail(id,c.lease,true);
  await assert.rejects(f.jobs.leased(id,c.lease),JobError);
  await f.jobs.ready(id);assert.equal(await f.jobs.claim(),null);
  f.advance(61);await f.jobs.ready(id);assert.equal((await f.jobs.claim()).attempts,2);
});
test("orphan sweep leaves recent objects intact",async()=>{
  const f=fixture();await f.env.REPORTS.put("reports/orphan",new Uint8Array([1]));
  await f.jobs.garbageCollect();assert.equal(f.objects.size,1);
  f.advance(86401);await f.jobs.garbageCollect();assert.equal(f.objects.size,0);
});
test("native routes reject absent service or runner credentials",async()=>{
  const f=fixture();
  const req=(path,secret)=>new Request("https://native.test"+path,{method:"POST",headers:secret?{Authorization:"Bearer "+secret}:{},body:"{}"});
  assert.equal((await worker.fetch(req("/runner/claim"),f.env)).status,404);
  assert.equal((await worker.fetch(req("/runner/claim",f.env.SERVICE_SECRET),f.env)).status,404);
  assert.equal((await worker.fetch(req("/api/v1/dashboard",f.env.SERVICE_SECRET),f.env)).status,404);
});

test("repository concurrency blocks a different revision until the lease completes",async()=>{
 const f=fixture(),a=await f.submit(),b=await f.jobs.submit(1,f.w,8,"d".repeat(40),{},f.authorize);
 await f.jobs.ready(a);await f.jobs.ready(b);const c=await f.jobs.claim();assert.ok(c);
 assert.equal(await f.jobs.claim(),null);await f.jobs.fail(c.id,c.lease);assert.ok(await f.jobs.claim());
});
test("queue admission cap preserves deduplication",async()=>{
 const f=fixture(),first=await f.submit();
 for(let i=1;i<30;i++)await f.jobs.submit(1,f.w,8,i.toString(16).padStart(40,"0"),{},f.authorize);
 assert.equal(await f.submit(),first);
 await assert.rejects(f.jobs.submit(1,f.w,8,"f".repeat(40),{},f.authorize),e=>e instanceof JobError&&e.status===429);
});
test("retention removes completed jobs and queues private object deletion",async()=>{
 const f=fixture(),id=await f.submit();await f.jobs.ready(id);const c=await f.jobs.claim();
 await f.jobs.publish(id,c.lease,f.report,f.authorize);f.advance(31*86400);
 await f.jobs.recover();await f.jobs.garbageCollect();assert.equal(f.objects.size,0);
 assert.equal(f.db.prepare("SELECT count(*) n FROM jobs").get().n,0);
});


test("comprehensive command validates evidence and rejects incomplete or mismatched reports",async()=>{
 const {validComprehensive}=await import("./jobs.mjs");
 const sha="a".repeat(40),names=["overview","contributors","activity","churn","hotspots","health","engineering"];
 const sections=Object.fromEntries(names.map(name=>[name,{evidence_id:"git-insights:"+name,source:name==="engineering"?"github_api":"git",observed_at:"2026-12-14T00:00:00Z",status:"complete",reason:null,metrics:["contributors","activity","churn","hotspots"].includes(name)?{rows:[],total_rows:0,returned_rows:0}:{}}]));
 const report={schema_version:2,command:"comprehensive",shallow:false,scope:{resolved_revision:sha},context:{github_metadata:{repository_id:8}},result:{sections,coverage:{scope:"reachable_history_at_revision",status:"complete"}}};
 assert.equal(JSON.parse(normalizeOptions({command:"comprehensive"},sha)).command,"comprehensive");
 assert.throws(()=>normalizeOptions({command:"comprehensive",paths:["src"]},sha),JobError);
 assert.equal(validComprehensive(report,sha,8),true);
 assert.equal(validComprehensive(report,sha,9),false);
 delete sections.health;
 assert.equal(validComprehensive(report,sha,8),false);
});


test("analysis run freezes selection, dispatches separate jobs and cancels only its own work",async()=>{
 const {AnalysisRuns}=await import("./analysis-runs.mjs"),f=fixture();
 f.db.prepare("INSERT INTO repositories VALUES(?,?,?,?,?)").run(f.w,9,7,"owner/second",0);
 const runs=new AnalysisRuns(f.env,()=>1000),data={mode:"all",request_key:"d".repeat(32)};
 const id=await runs.create(1,f.w,data);
 assert.equal(await runs.create(1,f.w,data),id);
 await assert.rejects(runs.create(1,f.w,{mode:"single",repository_ids:[8],request_key:data.request_key}),e=>e.code==="idempotency_conflict");
 f.db.prepare("INSERT INTO repositories VALUES(?,?,?,?,?)").run(f.w,10,7,"owner/later",0);
 const legacy=await f.submit();
 const resolved=[];
 await runs.tick(async(a,i,r)=>{resolved.push(r);return f.sha;},1);
 assert.deepEqual(resolved,[8]);
 let items=await runs.items(id);assert.equal(items.length,2);assert.equal(items[0].state,"dispatched");assert.equal(items[1].state,"pending");
 assert.equal(items[0].revision,f.sha);
 const authorize=async(a,i,r)=>({full_name:"owner/"+r});
 const detail=await runs.detail(1,f.w,id,authorize);assert.equal(detail.counts.queued,1);assert.equal(detail.counts.pending,1);
 await assert.rejects(runs.detail(2,f.other,id,authorize),e=>e.status===404);
 await runs.cancel(1,f.w,id);
 items=await runs.items(id);assert.equal(items[0].job_status,"cancelled");assert.equal(items[1].state,"cancelled");
 assert.equal(f.db.prepare("SELECT status FROM jobs WHERE id=?").get(legacy).status,"queued");
 assert.equal((await runs.detail(1,f.w,id,authorize)).status,"cancelled");
});

test("denied analysis child is unavailable without leaking repository data; other children proceed",async()=>{
 const {AnalysisRuns}=await import("./analysis-runs.mjs"),f=fixture(),runs=new AnalysisRuns(f.env,()=>1000);
 f.db.prepare("INSERT INTO repositories VALUES(?,?,?,?,?)").run(f.w,9,7,"owner/second",1);
 const id=await runs.create(1,f.w,{mode:"selected",repository_ids:[8,9],request_key:"e".repeat(32)});
 await runs.tick(async(a,i,r)=>{if(r===8)throw new JobError(403,"repository_unavailable");return f.sha;},2);
 const detail=await runs.detail(1,f.w,id,async(a,i,r)=>{if(r===8)throw new JobError(403,"repository_unavailable");return {full_name:"owner/second"};});
 assert.deepEqual(detail.items[0],{position:0,status:"unavailable",error_code:"repository_unavailable"});
 assert.equal(detail.items[1].status,"queued");
 assert.equal(detail.counts.unavailable,1);
 assert.equal(f.db.prepare("SELECT count(*) n FROM jobs").get().n,1);
});

test("analysis dispatch waits on duplicate active job without linking it, preserving pinned revision",async()=>{
 const {AnalysisRuns}=await import("./analysis-runs.mjs"),f=fixture();
 let now=1000;const runs=new AnalysisRuns(f.env,()=>now);
 const existing=await f.jobs.submit(1,f.w,8,f.sha,{command:"comprehensive"},f.authorize);
 const id=await runs.create(1,f.w,{mode:"single",repository_ids:[8],request_key:"f".repeat(32)});
 await runs.tick(async()=>f.sha);
 let item=(await runs.items(id))[0];assert.equal(item.state,"pending");assert.equal(item.job_id,null);assert.equal(item.revision,f.sha);
 await f.jobs.ready(existing);const c=await f.jobs.claim();await f.jobs.fail(c.id,c.lease);
 now+=61;await runs.tick(async(a,i,r,pinned)=>{assert.equal(pinned,f.sha);return pinned;});
 item=(await runs.items(id))[0];assert.equal(item.state,"dispatched");assert.notEqual(item.job_id,existing);
});

test("revoked or expired runs cannot enqueue children",async()=>{
 const {AnalysisRuns}=await import("./analysis-runs.mjs"),f=fixture();
 let now=1000;const runs=new AnalysisRuns(f.env,()=>now);
 const id=await runs.create(1,f.w,{mode:"all",request_key:"1".repeat(32)});
 await runs.tick(async()=>{await runs.cancel(1,f.w,id);return f.sha;});
 assert.equal(f.db.prepare("SELECT count(*) n FROM jobs").get().n,0);
 const other=await runs.create(1,f.w,{mode:"all",request_key:"2".repeat(32)});
 now+=86401;await runs.tick(async()=>{throw Error("must not resolve");});
 assert.equal((await runs.items(other))[0].error_code,"analysis_expired");
});
