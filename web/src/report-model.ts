import type {Job} from "./types.ts";
export type Report = {schema_version:1|2;command:string;scope:{resolved_revision?:string|null;since?:string|null;until?:string|null;group?:string|null};result:Record<string,unknown>|Record<string,unknown>[];shallow:boolean};
export function isReport(value: unknown, job: Job, command: string): value is Report {
 if(!value || typeof value!=="object")return false;
 const r=value as Partial<Report>;
 if(command==="comprehensive")return r.schema_version===2&&r.command===command&&r.scope?.resolved_revision===job.revision&&typeof r.shallow==="boolean"&&!!r.result&&!Array.isArray(r.result)&&typeof r.result.sections==="object"&&r.result.sections!==null&&!Array.isArray(r.result.sections)&&Object.values(r.result.sections).every(v=>!!v&&typeof v==="object"&&!Array.isArray(v));
 return r.schema_version===1&&r.command===command&&r.scope?.resolved_revision===job.revision&&typeof r.shallow==="boolean"&&!!r.result&&typeof r.result==="object"&&(!Array.isArray(r.result)||r.result.every(row=>!!row&&typeof row==="object"&&!Array.isArray(row)));
}
export function availableJobs(jobs:Job[], command:string){return jobs.filter(j=>j.status==="succeeded"&&j.command===command).sort((a,b)=>b.created_at-a.created_at||a.id.localeCompare(b.id));}
export function display(value:unknown):string{if(value===null||value===undefined)return "Unavailable";if(typeof value==="object")return JSON.stringify(value);return String(value);}
export function filterRows(rows:Record<string,unknown>[],query:string){const needle=query.trim().toLowerCase();return rows.filter(row=>Object.values(row).some(v=>display(v).toLowerCase().includes(needle)));}
export function chartRows(rows:Record<string,unknown>[],key:string){return rows.filter(row=>typeof row[key]==="number"&&Number.isFinite(row[key])&&(row[key] as number)>=0);}
