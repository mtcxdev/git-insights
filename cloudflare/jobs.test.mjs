import {test} from "node:test";
import assert from "node:assert/strict";
import {DatabaseSync} from "node:sqlite";
import {readFileSync} from "node:fs";
import {Jobs,normalizeOptions,JobError} from "./jobs.mjs";
import worker from "./native.mjs";

function fixture(){
  const db=new DatabaseSync(":memory:");
  db.exec("PRAGMA foreign_keys=ON");
  for(const name of ["0001_initial.sql","0002_dispatch.sql","0003_refresh.sql","0004_capacity.sql","0005_api_budget.sql","0006_hosted_limits.sql"])db.exec(readFileSync(new URL("./migrations/"+name,import.meta.url),"utf8"));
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
