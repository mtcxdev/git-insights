import {useEffect,useState} from "react";
import type {Job} from "./types";
import {getJson} from "./api";
import {availableJobs,chartRows,display,filterRows,isReport} from "./report-model";
import type {Report} from "./report-model";
import {demoReports} from "./demo-reports";
import {DocumentView} from "./DocumentView";
import {Interpretation} from "./Interpretation";
import type {InterpretationData} from "./Interpretation";
import {reportDocument} from "../../cloudflare/report-document.mjs";

function Bars({rows,label,metric}:{rows:Record<string,unknown>[];label:string;metric:string}){
 const valid=chartRows(rows,metric).slice(-30);
 const max=Math.max(1,...valid.map(row=>row[metric] as number));
 return <div className="chart" role="group" aria-label={metric+" by "+label}>{valid.map((row,i)=><div className="chart-row" key={i}><span title={display(row[label])}>{display(row[label])}</span><div className="bar-track"><div className="bar-fill" style={{width:((row[metric] as number)/max*100)+"%"}}/></div><strong>{display(row[metric])}</strong></div>)}</div>;
}
function DataTable({rows}:{rows:Record<string,unknown>[]}){
 const [page,setPage]=useState(0);
 const [query,setQuery]=useState("");
 const filtered=filterRows(rows,query);
 const cols=Array.from(new Set(rows.flatMap(row=>Object.keys(row))));
 const pageCount=Math.max(1,Math.ceil(filtered.length/20));
 const current=Math.min(page,pageCount-1);
 return <><div className="list-toolbar"><input className="report-search" placeholder="Filter results" aria-label="Filter report rows" value={query} onChange={e=>{setQuery(e.target.value);setPage(0);}}/><span className="muted">{filtered.length} rows</span></div>{filtered.length?<div className="table-scroll"><table><thead><tr>{cols.map(col=><th key={col}>{col.replaceAll("_"," ")}</th>)}</tr></thead><tbody>{filtered.slice(current*20,current*20+20).map((row,i)=><tr key={i}>{cols.map(col=><td key={col}>{display(row[col])}</td>)}</tr>)}</tbody></table></div>:<p className="report-message">No matching results.</p>}<div className="report-pagination"><button disabled={current===0} onClick={()=>setPage(current-1)}>Previous</button><span>Page {current+1} of {pageCount}</span><button disabled={current+1>=pageCount} onClick={()=>setPage(current+1)}>Next</button></div></>;
}
function Metrics({result}:{result:Record<string,unknown>}){return <div className="report-metrics">{Object.entries(result).map(([key,value])=><div key={key}><span>{key.replaceAll("_"," ")}</span><strong>{display(value)}</strong></div>)}</div>;}
function Engineering({result}:{result:Record<string,unknown>}){return <div className="engineering-grid">{Object.entries(result).map(([key,value])=>{const item=value as {available?:boolean;metrics?:Record<string,unknown>|null;reason?:string};return <section key={key}><h3>{key.replaceAll("_"," ")}</h3>{item?.available&&item.metrics?<Metrics result={item.metrics}/>:<p className="report-message">Unavailable · {item?.reason?.replaceAll("_"," ")??"No data"}</p>}</section>;})}</div>;}
export function ReportView({workspace,jobs,command,demo,initialJob}:{workspace:string;jobs:Job[];command:string;demo:boolean;initialJob?:string}){
 const candidates=availableJobs(jobs,command);
 const [chosen,setChosen]=useState(initialJob??"");
 const job=candidates.find(j=>j.id===chosen)??candidates[0];
 const [loaded,setLoaded]=useState<{key:string;report?:Report;error?:boolean}|null>(null);
 const [retry,setRetry]=useState(0);
 const [ai,setAi]=useState<{key:string;value:InterpretationData|null}|null>(null);
 const key=workspace+":"+command+":"+(job?.id??"");
 useEffect(()=>{if(!job)return;const controller=new AbortController();const request=demo?Promise.resolve(demoReports[command]):getJson<unknown>("/api/v1/workspaces/"+encodeURIComponent(workspace)+"/jobs/"+encodeURIComponent(job.id)+"/report",controller.signal);
 request.then(value=>{if(!controller.signal.aborted)setLoaded(isReport(value,job,command)?{key,report:value}:{key,error:true});}).catch(()=>{if(!controller.signal.aborted)setLoaded({key,error:true});});return()=>controller.abort();},[key,retry,demo]);
 const report=loaded?.key===key?loaded.report:undefined;
 function download(format:string){
 if(!job||!report)return;
 if(demo){if(format!=="json")return;const url=URL.createObjectURL(new Blob([JSON.stringify(report,null,2)],{type:"application/json"}));const link=document.createElement("a");link.href=url;link.download="git-insights-preview.json";link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);return;}
 const link=document.createElement("a");link.href="/api/v1/workspaces/"+encodeURIComponent(workspace)+"/jobs/"+encodeURIComponent(job.id)+"/export?format="+encodeURIComponent(format);link.download="git-insights."+({markdown:"md"}[format as "markdown"]??format);link.click();
 }
 if(!job)return <p className="report-message">No completed {command} report for this selection.</p>;
 return <><div className="report-toolbar"><label><span>Snapshot</span><select value={job.id} onChange={e=>setChosen(e.target.value)}>{candidates.map(j=><option key={j.id} value={j.id}>{j.revision.slice(0,7)} · {new Date(j.created_at*1000).toLocaleDateString()}</option>)}</select></label>{report&&<div className="report-exports">{(demo||command==="comprehensive"?["json"]:["json","csv","markdown","html"]).map(format=><button key={format} onClick={()=>download(format)}>{format.toUpperCase()}</button>)}</div>}</div>{report?<><div className="report-context">Revision {report.scope.resolved_revision?.slice(0,12)} · {report.scope.since??"All dates"}{report.scope.until?" – "+report.scope.until:""}{report.shallow?" · Incomplete shallow history":""}</div>{command==="comprehensive"?<>{!demo&&<Interpretation key={key} workspace={workspace} job={job.id} onChange={value=>setAi({key,value})}/>}<DocumentView key={key} blocks={reportDocument({...report,interpretation:ai?.key===key?ai.value:null})}/></>:Array.isArray(report.result)?<>{command==="activity"&&<Bars rows={report.result} label="period" metric="commits"/>}{command==="contributors"&&<Bars rows={report.result.slice(0,10)} label="name" metric="commits"/>}{command==="hotspots"&&<Bars rows={report.result.slice(0,10)} label="path" metric="commits"/>}<DataTable key={key} rows={report.result}/></>:command==="engineering"?<Engineering result={report.result}/>:<Metrics result={report.result}/>}</>:loaded?.key===key&&loaded.error?<div className="report-message" role="alert">Report unavailable. <button onClick={()=>setRetry(n=>n+1)}>Retry</button></div>:<p role="status" className="report-message">Loading report…</p>}</>;
}
