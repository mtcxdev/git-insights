// Native persistence/dispatch service. Public user auth is intentionally not exposed.
// AUTH is a private service binding implementing current actor access + scoped token issuance.
import {Jobs,JobError} from "./jobs.mjs";
import {AnalysisRuns} from "./analysis-runs.mjs";
import {Interpretations} from "./interpretation.mjs";
const encoder=new TextEncoder();
function authorized(request,secret){
  if(typeof secret!=="string"||secret.length<32)return false;
  const a=encoder.encode(request.headers.get("Authorization")??""),b=encoder.encode("Bearer "+secret);
  if(a.length!==b.length)return false;
  // Workers provides constant-time equality for equally sized byte buffers.
  if(typeof crypto.subtle.timingSafeEqual==="function")return crypto.subtle.timingSafeEqual(a,b);
  let diff=0;for(let i=0;i<a.length;i++)diff|=a[i]^b[i];return diff===0;
}
function response(payload,status=200){
  return Response.json(payload,{status,headers:{"Cache-Control":"no-store","X-Content-Type-Options":"nosniff"}});
}
async function read(request,limit=65536){
  const declared=request.headers.get("content-length");
  if(declared!==null&&(!/^\d+$/.test(declared)||Number(declared)>limit))throw new JobError(413,"request_too_large");
  if(!request.body)throw new JobError(400,"invalid_json");
  const reader=request.body.getReader();let length=0;const chunks=[];
  try{
    while(true){const {value,done}=await reader.read();if(done)break;length+=value.byteLength;if(length>limit){await reader.cancel();throw new JobError(413,"request_too_large");}chunks.push(value);}
  }finally{reader.releaseLock();}
  const bytes=new Uint8Array(length);let offset=0;for(const chunk of chunks){bytes.set(chunk,offset);offset+=chunk.byteLength;}
  try{const value=JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(bytes));if(!value||typeof value!=="object"||Array.isArray(value))throw new Error();return value;}catch{throw new JobError(400,"invalid_json");}
}
async function broker(env,actor,installation,repository,command=null){
  if(!env.AUTH||typeof env.AUTH_BROKER_SECRET!=="string"||env.AUTH_BROKER_SECRET.length<32)throw new JobError(503,"authorization_unavailable");
  const res=await env.AUTH.fetch("https://auth.internal/"+(command?"grant":"authorize"),{method:"POST",headers:{"Content-Type":"application/json",Authorization:"Bearer "+env.AUTH_BROKER_SECRET},body:JSON.stringify({actor,installation_id:installation,repository_id:repository,command})});
  if(!res.ok)throw new JobError(res.status===401||res.status===403||res.status===404?403:503,"authorization_unavailable");
  const data=await res.json();
  if(data.actor!==actor||data.repository_id!==repository||data.installation_id!==installation||data.allowed!==true)throw new JobError(403,"authorization_unavailable");
  if(command){
    const repo=data.repo,grant=data.grant;
    if(!repo||!grant||repo.repository_id!==repository||repo.installation_id!==installation||grant.repository_id!==repository||grant.installation_id!==installation||
      typeof repo.full_name!=="string"||!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(repo.full_name)||typeof repo.private!=="boolean"||
      typeof grant.token!=="string"||!/^[!-~]{1,512}$/.test(grant.token)||!Number.isFinite(grant.expires_at)||grant.expires_at<=Date.now()/1000+300||grant.expires_at>Date.now()/1000+3700)throw new JobError(503,"invalid_grant");
  }
  return data;
}
async function resolveSnapshot(env,actor,installation,repository,revision){
 if(!env.AUTH||typeof env.AUTH_BROKER_SECRET!=="string"||env.AUTH_BROKER_SECRET.length<32)throw new JobError(503,"authorization_unavailable");
 const res=await env.AUTH.fetch("https://auth.internal/resolve",{method:"POST",headers:{"Content-Type":"application/json",Authorization:"Bearer "+env.AUTH_BROKER_SECRET},body:JSON.stringify({actor,installation_id:installation,repository_id:repository,revision})});
 if(!res.ok)throw new JobError([401,403,404].includes(res.status)?403:503,"authorization_unavailable");
 const data=await res.json();
 if(data.actor!==actor||data.installation_id!==installation||data.repository_id!==repository||data.allowed!==true||typeof data.revision!=="string"||!/^[a-f0-9]{40}$/.test(data.revision))throw new JobError(503,"revision_unavailable");
 return data.revision;
}
export default {
  async fetch(request,env){
    const path=new URL(request.url).pathname;
    const runner=path.startsWith("/runner/"),service=path.startsWith("/service/");
    if(request.method!=="POST"||(!runner&&!service)||!authorized(request,runner?env.RUNNER_SECRET:env.SERVICE_SECRET))return response({error:"not_found"},404);
    const jobs=new Jobs(env);
    const authorize=(...args)=>broker(env,...args);
    try{
      const data=await read(request,path==="/runner/finish"?18*1024*1024:65536);
      if(path==="/service/submit")return response({id:await jobs.submit(data.actor,data.workspace_id,data.repository_id,data.revision,data.options??{},authorize)},202);
      if(path==="/service/report"){
        const bytes=await jobs.report(data.actor,data.workspace_id,data.job_id,authorize);
        return new Response(bytes,{headers:{"Content-Type":"application/json","Cache-Control":"no-store","X-Content-Type-Options":"nosniff"}});
      }
      if(path==="/runner/claim"){
        const job=await jobs.claim();if(!job)return response({job:null});
        try{
          const grant=await broker(env,job.requested_by,job.installation_id,job.repository_id,job.options.command);
          await jobs.leased(job.id,job.lease);
          return response({job:{id:job.id,lease:job.lease,revision:job.revision,options:job.options,repo:grant.repo,grant:grant.grant}});
        }catch(error){
          if(error instanceof JobError){try{await jobs.fail(job.id,job.lease,error.status>=500);}catch{}return response({job:null});}throw error;
        }
      }
      if(path==="/runner/active"){
        try{await jobs.leased(data.job_id,data.lease);return response({active:true});}
        catch(error){if(error instanceof JobError&&error.status===404)return response({active:false});throw error;}
      }
      if(path==="/runner/finish"){
        if("report" in data){const published=await jobs.publish(data.job_id,data.lease,data.report,authorize);if(data.report.command==="comprehensive"&&env.GI_ENABLE_AI==="1"){try{await env.SCAN_QUEUE.send({kind:"interpret"});}catch{/* cron recovers */}}return response(published);}
        await jobs.fail(data.job_id,data.lease,false);return response({ok:true});
      }
      return response({error:"not_found"},404);
    }catch(error){return error instanceof JobError?response({error:error.code},error.status):response({error:"internal_error"},500);}
  },
  async queue(batch,env){
    const jobs=new Jobs(env);
    for(const message of batch.messages){
      try{
        if(message.body?.kind==="interpret"){await new Interpretations(env).tick((...args)=>broker(env,...args));message.ack();continue;}
        if(!message.body||typeof message.body.job_id!=="string"||!/^[a-f0-9]{32}$/.test(message.body.job_id)){message.ack();continue;}
        await jobs.ready(message.body.job_id);message.ack();
      }catch{message.retry({delaySeconds:30});}
    }
  },
  async scheduled(_event,env){
    const jobs=new Jobs(env);
    await jobs.recover();
    await new AnalysisRuns(env).tick((...args)=>resolveSnapshot(env,...args),3);
    await jobs.garbageCollect();
    await new Interpretations(env).tick((...args)=>broker(env,...args));
    const counts=(await env.DB.prepare("SELECT status,count(*) AS n FROM jobs GROUP BY status").all()).results;
    const oldest=await env.DB.prepare("SELECT min(created_at) AS t FROM jobs WHERE status='queued'").first();
    const reports=await env.DB.prepare("SELECT count(*) AS n FROM reports").first();
    console.log(JSON.stringify({event:"maintenance",jobs:Object.fromEntries(counts.map(x=>[x.status,x.n])),oldest_queue_seconds:oldest?.t==null?0:Math.max(0,Math.floor(Date.now()/1000)-oldest.t),reports:reports.n}));
  }
};
