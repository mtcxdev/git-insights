import {JobError} from "./jobs.mjs";
import {reportDocument,documentMarkdown,documentHtml} from "./report-document.mjs";
const text=v=>v===null||v===undefined?"Unavailable":typeof v==="string"?v:JSON.stringify(v);
const escape=v=>text(v).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const md=v=>Array.from(text(v),c=>/[!-\/:-@\[-`{-~\x00-\x1f\x7f]/.test(c)?"&#"+c.charCodeAt(0)+";":c).join("");
function csv(v){let s=text(v);if(typeof v!=="number"&&(/^[\s\x00-\x1f]*[=+\-@＝＋－＠]/u.test(s)||/^[\t\r\n]/.test(s)))s="'"+s;return '"'+s.replaceAll('"','""')+'"';}
export function exportReport(report,format){
 if(format==="json")return {text:JSON.stringify(report,null,2)+"\n",mime:"application/json; charset=utf-8",ext:"json"};
 if(format==="markdown")return {text:documentMarkdown(reportDocument(report)),mime:"text/markdown; charset=utf-8",ext:"md"};
 if(format==="html")return {text:documentHtml(reportDocument(report)),mime:"text/html; charset=utf-8",ext:"html"};
 if(format==="csv"&&report.schema_version===2)throw new JobError(400,"section_csv_required");
 const result=report.result,cols=Array.isArray(result)?[...new Set(result.flatMap(row=>Object.keys(row)))]:["metric","value"];
 const rows=Array.isArray(result)?result.map(row=>cols.map(k=>row[k])):Object.entries(result);
 if(format==="csv")return {text:cols.length?[cols,...rows].map(r=>r.map(csv).join(",")).join("\r\n")+"\r\n":"",mime:"text/csv; charset=utf-8",ext:"csv"};
 throw new JobError(400,"invalid_format");
}
