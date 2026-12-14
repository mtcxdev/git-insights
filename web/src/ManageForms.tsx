import {useEffect,useState} from "react";
import type {FormEvent} from "react";
import type {Repository,Job} from "./types";
import {Icon} from "./icons";
import {githubInstallUrl} from "./model";

async function request<T>(path:string,method="GET",data?:object,signal?:AbortSignal):Promise<T>{
 const response=await fetch("/api/v1/"+path,{method,credentials:"same-origin",cache:"no-store",redirect:"error",headers:{Accept:"application/json",...(data?{"Content-Type":"application/json"}:{})},body:data?JSON.stringify(data):undefined,signal});
 if(!response.ok)throw new Error(response.status===401?"Sign in again to continue.":response.status===403||response.status===404?"Access or resource unavailable.":"Request failed. Try again.");
 return response.json();
}
function useMutation(done:()=>void){
 const [busy,setBusy]=useState(false),[error,setError]=useState("");
 async function run(action:()=>Promise<unknown>){if(busy)return;setBusy(true);setError("");try{await action();done();}catch(e){setError(e instanceof Error?e.message:"Request failed.");}finally{setBusy(false);}}
 return {busy,error,run};
}
export function CreateWorkspace({done}:{done:()=>void}){
 const [name,setName]=useState(""),m=useMutation(done);
 return <form className="manage-form" onSubmit={e=>{e.preventDefault();void m.run(()=>request("workspaces","POST",{name}));}}><label>Workspace name<input required maxLength={100} value={name} onChange={e=>setName(e.target.value)} placeholder="My projects"/></label><button className="button" disabled={m.busy}>Create workspace</button>{m.error&&<p role="alert">{m.error}</p>}</form>;
}
export function ConnectRepository({workspace,done}:{workspace:string;done:()=>void}){
 const [installations,setInstallations]=useState<{id:number;account:string}[]>([]),[repos,setRepos]=useState<Repository[]>([]),[iid,setIid]=useState(""),[rid,setRid]=useState(""),[error,setError]=useState(""),[open,setOpen]=useState(false),[loading,setLoading]=useState(false);
 const m=useMutation(done);
 const installUrl=githubInstallUrl(location.origin,import.meta.env.VITE_GITHUB_APP_SLUG);
 const [refresh,setRefresh]=useState(0);
 const installLink=installUrl&&<a className="button secondary-button" href={installUrl} target="_blank" rel="noopener noreferrer"><Icon name="github"/>Install GitHub App<Icon name="external" size={13}/></a>;
 useEffect(()=>{if(!open)return;const c=new AbortController();setLoading(true);setError("");setInstallations([]);setIid("");request<{id:number;account:string}[]>("installations","GET",undefined,c.signal).then(v=>{if(!c.signal.aborted)setInstallations(v);}).catch(e=>{if(!c.signal.aborted)setError(e.message);}).finally(()=>{if(!c.signal.aborted)setLoading(false);});return()=>c.abort();},[open,refresh]);
 useEffect(()=>{setRepos([]);setRid("");if(!iid||!open)return;const c=new AbortController();setLoading(true);setError("");request<Repository[]>("installations/"+encodeURIComponent(iid)+"/repositories","GET",undefined,c.signal).then(v=>{if(!c.signal.aborted)setRepos(v);}).catch(e=>{if(!c.signal.aborted)setError(e.message);}).finally(()=>{if(!c.signal.aborted)setLoading(false);});return()=>c.abort();},[iid,open]);
 if(!open)return <div className="repository-actions">{installLink}<button className="button" onClick={()=>setOpen(true)}>Connect repository</button></div>;
 return <div className="repository-connect"><div className="repository-actions">{installLink}<button className="button secondary-button" disabled={loading||m.busy} onClick={()=>setRefresh(n=>n+1)}>Refresh installations</button></div><form className="manage-form" onSubmit={e=>{e.preventDefault();void m.run(()=>request("workspaces/"+workspace+"/repositories","POST",{installation_id:Number(iid),repository_id:Number(rid)}));}}><label>GitHub installation<select required value={iid} onChange={e=>setIid(e.target.value)}><option value="">Choose installation</option>{installations.map(i=><option key={i.id} value={i.id}>{i.account}</option>)}</select></label><label>Repository<select required value={rid} onChange={e=>setRid(e.target.value)}><option value="">Choose repository</option>{repos.map(r=><option key={r.repository_id} value={r.repository_id}>{r.full_name}</option>)}</select></label><div className="manage-actions"><button className="button" disabled={m.busy||loading||!rid}>Connect</button><button type="button" onClick={()=>setOpen(false)}>Close</button></div>{loading&&<p role="status">Loading GitHub repositories…</p>}{!loading&&!installations.length&&!error&&<p>{installUrl?"Install the GitHub App, then refresh installations.":"Install your configured GitHub App on your account first."}</p>}{(error||m.error)&&<p role="alert">{error||m.error}</p>}</form></div>;
}
export function ScanForm({workspace,repos,done}:{workspace:string;repos:Repository[];done:()=>void}){
 const [rid,setRid]=useState(""),[command,setCommand]=useState("overview"),[revision,setRevision]=useState(""),m=useMutation(done);
 function submit(e:FormEvent){e.preventDefault();void m.run(()=>request("workspaces/"+workspace+"/jobs","POST",{repository_id:Number(rid),revision:revision.trim()||null,options:{command}}));}
 return <form className="manage-form" onSubmit={submit}><label>Repository<select required value={rid} onChange={e=>setRid(e.target.value)}><option value="">Choose repository</option>{repos.map(r=><option key={r.repository_id} value={r.repository_id}>{r.full_name}</option>)}</select></label><label>Report<select value={command} onChange={e=>setCommand(e.target.value)}>{["overview","contributors","activity","churn","hotspots","health","engineering"].map(c=><option key={c}>{c}</option>)}</select></label><label>Commit SHA (optional)<input value={revision} onChange={e=>setRevision(e.target.value)} pattern="[a-f0-9]{40}" placeholder="Latest default branch"/></label><button className="button" disabled={m.busy||!rid}>Start scan</button>{m.error&&<p role="alert">{m.error}</p>}</form>;
}
export function CancelScan({workspace,jobs,done}:{workspace:string;jobs:Job[];done:()=>void}){
 const active=jobs.filter(j=>j.status==="queued"||j.status==="running"),[id,setId]=useState(""),m=useMutation(done);
 if(!active.length)return null;
 return <form className="manage-form" onSubmit={e=>{e.preventDefault();void m.run(()=>request("workspaces/"+workspace+"/jobs/"+id+"/cancel","POST",{}));}}><label>Active scan<select required value={id} onChange={e=>setId(e.target.value)}><option value="">Choose scan</option>{active.map(j=><option key={j.id} value={j.id}>{j.command??"Scan"} · {j.revision.slice(0,7)} · {j.status}</option>)}</select></label><button className="button" disabled={m.busy||!id}>Cancel scan</button>{m.error&&<p role="alert">{m.error}</p>}</form>;
}

export function PrivacyAction({path,label,detail,done}:{path:string;label:string;detail:string;done:()=>void}){
 const [open,setOpen]=useState(false),[confirm,setConfirm]=useState(""),m=useMutation(done);
 return <div className="panel-note"><h3>{label}</h3><p>{detail}</p>{!open?<button className="button" onClick={()=>setOpen(true)}>{label}</button>:<form className="manage-form" onSubmit={e=>{e.preventDefault();if(confirm==="DELETE")void m.run(()=>request(path,"DELETE",{confirm}));}}><label>Type DELETE to confirm<input value={confirm} onChange={e=>setConfirm(e.target.value)} autoComplete="off" required/></label><button className="button" disabled={confirm!=="DELETE"||m.busy}>{label}</button><button type="button" onClick={()=>{setOpen(false);setConfirm("");}}>Cancel</button>{m.error&&<p role="alert">{m.error}</p>}</form>}</div>;
}
