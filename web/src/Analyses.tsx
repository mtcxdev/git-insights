import {useEffect,useRef,useState} from "react";
import type {Repository,Job} from "./types";
import {getJson} from "./api";
import {Icon} from "./icons";
import {ReportView} from "./ReportView";
import {DocumentView} from "./DocumentView";
import {isReport} from "./report-model";
import type {Report} from "./report-model";
import type {Block} from "../../cloudflare/report-document.mjs";
import {humanize} from "../../cloudflare/report-document.mjs";
type Run={id:string;status:string;total:number;counts:Record<string,number>;created_at:number};
type Item={position:number;repository_id?:number;full_name?:string;revision?:string;job_id?:string;status:string;error_code?:string};
type Detail=Run&{items:Item[]};
const base=(w:string)=>"/api/v1/workspaces/"+encodeURIComponent(w)+"/analyses";
const key=()=>crypto.randomUUID().replaceAll("-","");
async function post<T>(url:string,data:object):Promise<T>{
 const r=await fetch(url,{method:"POST",credentials:"same-origin",cache:"no-store",redirect:"error",headers:{"Content-Type":"application/json",Accept:"application/json"},body:JSON.stringify(data)});
 if(!r.ok)throw Error(r.status===429?"Analysis limit reached. Try again later.":r.status===401?"Your session has expired.":"Request failed. Try again.");
 return r.json();
}
export function ScanSelection({workspace,repos,done,demo=false}:{workspace:string;repos:Repository[];done:(id:string)=>void;demo?:boolean}){
 const [ids,setIds]=useState<number[]>([]),[query,setQuery]=useState(""),[busy,setBusy]=useState(false),[error,setError]=useState("");
 const request=useRef<{signature:string;key:string}|null>(null);
 const selected=ids.filter(id=>repos.some(r=>r.repository_id===id));
 const visible=repos.filter(r=>r.full_name.toLowerCase().includes(query.trim().toLowerCase()));
 async function submit(all:boolean){
  if(busy||(!all&&!selected.length)||!repos.length)return;
  const payload=all?{mode:"all"}:{mode:selected.length===1?"single":"selected",repository_ids:[...selected].sort((a,b)=>a-b)};
  const signature=JSON.stringify(payload);if(request.current?.signature!==signature)request.current={signature,key:key()};
  setBusy(true);setError("");
  try{const res=await post<{id:string}>(base(workspace),{...payload,request_key:request.current.key});request.current=null;done(res.id);}catch(e){setError(e instanceof Error?e.message:"Unable to start analysis.");}finally{setBusy(false);}
 }
 return <div className="scan-selection"><div className="scan-selection-top"><label className="search"><Icon name="search"/><input aria-label="Search repositories to scan" placeholder="Search repositories" value={query} onChange={e=>setQuery(e.target.value)}/></label><button className="text-button" onClick={()=>setIds(visible.every(r=>selected.includes(r.repository_id))?selected.filter(id=>!visible.some(r=>r.repository_id===id)):[...new Set([...selected,...visible.map(r=>r.repository_id)])])}>Toggle visible</button></div><div className="scan-selection-list">{visible.map(r=><label key={r.repository_id}><input type="checkbox" checked={selected.includes(r.repository_id)} disabled={busy} onChange={e=>setIds(e.target.checked?[...selected,r.repository_id]:selected.filter(id=>id!==r.repository_id))}/><Icon name={r.private?"lock":"repositories"}/><span>{r.full_name}<small>{r.private?"Private":"Public"}</small></span></label>)}{!visible.length&&<p className="muted">No repositories found.</p>}</div><div className="scan-selection-footer"><span>{selected.length} selected · {repos.length} connected</span><div className="analysis-actions"><button className="button secondary-button" disabled={busy||!repos.length||demo} onClick={()=>void submit(true)}>Scan all connected</button><button className="button" disabled={busy||!selected.length||demo} onClick={()=>void submit(false)}>{busy?"Submitting…":"Scan selected"}</button></div></div><p className="muted">Revisions are pinned as the queue admits each repository.{demo?" Preview only.":""}</p>{error&&<p role="alert">{error}</p>}</div>;
}
function status(s:string){return s==="succeeded"?"Report ready":s==="running"?"Scanning":s==="pending"?"Waiting":humanize(s);}
function RunProgress({run}:{run:Run}){
 const done=(run.counts.succeeded??0)+(run.counts.failed??0)+(run.counts.cancelled??0)+(run.counts.unavailable??0);
 return <div className="run-progress"><progress max={Math.max(1,run.total)} value={done} aria-label="Repositories processed"/><span>{done} / {run.total} processed · {run.counts.succeeded??0} reports ready</span></div>;
}
export function AnalysisRuns({workspace,initial,manage,onReport,portfolio=false,demo=false}:{workspace:string;initial?:string;manage:boolean;onReport:(job:Job)=>void;portfolio?:boolean;demo?:boolean}){
 const [runs,setRuns]=useState<Run[]>([]),[chosen,setChosen]=useState(initial??""),[detail,setDetail]=useState<Detail|null>(null),[error,setError]=useState(""),[loading,setLoading]=useState(true),[version,setVersion]=useState(0),[busy,setBusy]=useState(false);
 const retryKey=useRef<{id:string;key:string}|null>(null);
 useEffect(()=>{if(initial)setChosen(initial)},[initial]);
 useEffect(()=>{if(demo){setLoading(false);return;}const c=new AbortController();let timer:ReturnType<typeof setTimeout>;
  async function poll(){try{const rows=await getJson<Run[]>(base(workspace),c.signal);const selected=rows.find(r=>r.id===chosen)?.id??rows[0]?.id??"";const next=selected?await getJson<Detail>(base(workspace)+"/"+encodeURIComponent(selected),c.signal):null;if(c.signal.aborted)return;setRuns(rows);setDetail(next);if(selected!==chosen)setChosen(selected);setError("");}catch{if(!c.signal.aborted){setError("Unable to load analysis runs.");setDetail(null);setRuns([]);}}finally{if(!c.signal.aborted){setLoading(false);timer=setTimeout(poll,15000);}}}
  void poll();return()=>{c.abort();clearTimeout(timer)};
 },[workspace,chosen,version,demo]);
 async function action(kind:"cancel"|"retry"){if(!detail||busy)return;setBusy(true);setError("");const id=detail.id;if(kind==="retry"&&retryKey.current?.id!==id)retryKey.current={id,key:key()};try{const r=await post<{id?:string}>(base(workspace)+"/"+id+"/"+kind,kind==="retry"?{request_key:retryKey.current?.key}:{});if(r.id){retryKey.current=null;setChosen(r.id);setDetail(null);}setVersion(v=>v+1);}catch(e){setError(e instanceof Error?e.message:"Request failed.");}finally{setBusy(false);}}
 const current=detail?.id===chosen?detail:null;
 return <div className="analysis-runs">{loading&&<p role="status" className="muted">Loading analyses…</p>}{error&&<p role="alert">{error} <button className="text-button" onClick={()=>setVersion(v=>v+1)}>Retry</button></p>}{!loading&&!runs.length&&!error&&<p className="report-message">{demo?"Grouped runs are available in the live application.":"No analysis runs yet. Start one from Repositories."}</p>}{runs.length>0&&<div className="report-toolbar"><label><span>Analysis run</span><select value={chosen} onChange={e=>{setChosen(e.target.value);setDetail(null)}}>{runs.map(r=><option key={r.id} value={r.id}>{new Date(r.created_at*1000).toLocaleString()} · {r.total} repositories · {humanize(r.status)}</option>)}</select></label><button className="text-button" onClick={()=>setVersion(v=>v+1)}>Refresh</button></div>}{current&&<><div className="analysis-summary"><div><strong>{humanize(current.status)}</strong><RunProgress run={current}/></div>{manage&&<div className="analysis-actions">{current.status==="in_progress"&&<button className="button secondary-button" disabled={busy} onClick={()=>void action("cancel")}>Cancel run</button>}{current.items.some(i=>i.repository_id&&["failed","cancelled","unavailable"].includes(i.status))&&<button className="button secondary-button" disabled={busy} onClick={()=>void action("retry")}>Retry failed</button>}</div>}</div><div className="table-scroll"><table><thead><tr><th>Repository</th><th>Revision</th><th>Status</th><th>Report</th></tr></thead><tbody>{current.items.map(i=><tr key={i.position}><td>{i.full_name??"Unavailable repository"}</td><td>{i.revision?.slice(0,7)??"Pending"}</td><td>{status(i.status)}{i.error_code&&<small className="analysis-error">{humanize(i.error_code)}</small>}</td><td>{i.status==="succeeded"&&i.job_id&&i.revision&&i.repository_id?<button className="text-button" onClick={()=>onReport({id:i.job_id!,revision:i.revision!,repository_id:i.repository_id!,command:"comprehensive",status:"succeeded",created_at:current.created_at})}>Read report</button>:"—"}</td></tr>)}</tbody></table></div>{portfolio&&<Portfolio key={current.id+":"+current.items.map(i=>i.status+":"+i.job_id).join(",")} workspace={workspace} run={current}/>}</>}</div>;
}
type PortfolioRow={name:string;revision:string;status:string;commits:number|null;files:number|null;contributors:number|null;coverage:string};
const count=(v:unknown)=>typeof v==="number"&&Number.isSafeInteger(v)&&v>=0?v:null;
function portfolioDocument(rows:PortfolioRow[],total:number):Block[]{
 const sum=(k:"commits"|"files")=>{const known=rows.filter(r=>r[k]!==null);return known.length?known.reduce((n,r)=>n+(r[k]??0),0)+" ("+known.length+" repositories)":"Unavailable";};
 return [{kind:"heading",level:1,text:"Portfolio analysis"},{kind:"paragraph",text:"Reports loaded: "+rows.filter(r=>r.status==="Report ready").length+" / "+total+". Totals sum repository snapshots and are not deduplicated across forks or shared history."},{kind:"table",columns:["Metric","Value"],rows:[["Recorded commits",sum("commits")],["Tracked files",sum("files")],["Unique contributors","Not aggregated across repositories"]]},{kind:"heading",level:2,text:"Repository comparison"},{kind:"table",columns:["Repository","Revision","Status","Commits","Files","Contributors","Coverage"],rows:rows.map(r=>[r.name,r.revision,r.status,String(r.commits??"Unavailable"),String(r.files??"Unavailable"),String(r.contributors??"Unavailable"),r.coverage])},{kind:"heading",level:2,text:"Limitations"},{kind:"paragraph",text:"Repositories are pinned at different times. Totals exclude unreadable or incomplete metrics; contributor counts are not unique people across the portfolio. AI synthesis is not included."}];
}
function Portfolio({workspace,run}:{workspace:string;run:Detail}){
 const [blocks,setBlocks]=useState<Block[]|null>(null),[progress,setProgress]=useState<number|null>(null);
 const controller=useRef<AbortController|null>(null);
 useEffect(()=>()=>controller.current?.abort(),[]);
 async function generate(){
  controller.current?.abort();const c=new AbortController();controller.current=c;setBlocks(null);setProgress(0);
  const rows:PortfolioRow[]=[];
  for(const item of run.items){if(c.signal.aborted)return;
   const row:PortfolioRow={name:item.full_name??"Unavailable repository",revision:item.revision?.slice(0,12)??"Pending",status:status(item.status),commits:null,files:null,contributors:null,coverage:"Unavailable"};
   if(item.status==="succeeded"&&item.job_id&&item.repository_id&&item.revision){
    try{const job={id:item.job_id,repository_id:item.repository_id,revision:item.revision,status:"succeeded" as const,command:"comprehensive",created_at:run.created_at};const value=await getJson<unknown>("/api/v1/workspaces/"+encodeURIComponent(workspace)+"/jobs/"+encodeURIComponent(job.id)+"/report",c.signal);if(!isReport(value,job,"comprehensive"))throw Error();const result=(value as Report).result as {sections?:{overview?:{status?:string;metrics?:Record<string,unknown>}};coverage?:{status?:string}};const overview=result.sections?.overview;if(overview?.status==="complete"){row.commits=count(overview.metrics?.commits);row.files=count(overview.metrics?.tracked_files);row.contributors=count(overview.metrics?.contributors);}row.coverage=result.coverage?.status??"Unavailable";}catch{row.status="Report unavailable";}
   }
   rows.push(row);if(!c.signal.aborted)setProgress(rows.length);
  }
  if(!c.signal.aborted){setBlocks(portfolioDocument(rows,run.total));setProgress(null);}
 }
 return <section className="portfolio-box"><div className="analysis-actions"><button className="button" disabled={progress!==null||!run.counts.succeeded} onClick={()=>void generate()}>Generate portfolio report</button>{progress!==null&&<button className="button secondary-button" onClick={()=>{controller.current?.abort();setProgress(null);}}>Cancel</button>}</div>{progress!==null&&<p role="status">Reading reports · {progress} / {run.total}</p>}{blocks&&<DocumentView blocks={blocks} name="git-insights-portfolio"/>}</section>;
}
export function ReportLibrary({workspace,jobs,repos,demo,initial}:{workspace:string;jobs:Job[];repos:Repository[];demo:boolean;initial?:Job}){
 const candidates=jobs.filter(j=>j.status==="succeeded");const [choice,setChoice]=useState(initial?.id??"");
 const rows=initial&&!candidates.some(j=>j.id===initial.id)?[initial,...candidates]:candidates;
 const sorted=[...rows].sort((a,b)=>Number(b.command==="comprehensive")-Number(a.command==="comprehensive")||b.created_at-a.created_at);
 const job=sorted.find(j=>j.id===choice)??sorted[0];
 return <>{job?<><div className="report-toolbar"><label><span>Repository report</span><select value={job.id} onChange={e=>setChoice(e.target.value)}>{sorted.map(j=><option key={j.id} value={j.id}>{repos.find(r=>r.repository_id===j.repository_id)?.full_name??"Repository"} · {humanize(j.command??"report")} · {j.revision.slice(0,7)}</option>)}</select></label></div><ReportView key={job.id} workspace={workspace} jobs={[job]} command={job.command??"overview"} demo={demo} initialJob={job.id}/></>:<p className="report-message">No completed reports yet.</p>}</>;
}
