import {JobError} from "./jobs.mjs";
const text=v=>v===null||v===undefined?"Unavailable":typeof v==="string"?v:JSON.stringify(v);
const escape=v=>text(v).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const md=v=>Array.from(text(v),c=>/[!-\/:-@\[-`{-~\x00-\x1f\x7f]/.test(c)?"&#"+c.charCodeAt(0)+";":c).join("");
function csv(v){let s=text(v);if(typeof v!=="number"&&(/^[\s\x00-\x1f]*[=+\-@＝＋－＠]/u.test(s)||/^[\t\r\n]/.test(s)))s="'"+s;return '"'+s.replaceAll('"','""')+'"';}
export function exportReport(report,format){
 if(format==="json")return {text:JSON.stringify(report,null,2)+"\n",mime:"application/json; charset=utf-8",ext:"json"};
 const result=report.result,cols=Array.isArray(result)?[...new Set(result.flatMap(row=>Object.keys(row)))]:["metric","value"];
 const rows=Array.isArray(result)?result.map(row=>cols.map(k=>row[k])):Object.entries(result);
 if(format==="csv")return {text:cols.length?[cols,...rows].map(r=>r.map(csv).join(",")).join("\r\n")+"\r\n":"",mime:"text/csv; charset=utf-8",ext:"csv"};
 const context=Object.entries(report).filter(([k])=>k!=="result");
 if(format==="markdown")return {text:["# Git Insights report","",...context.map(([k,v])=>"- **"+md(k)+"**: "+md(v)),"",...(cols.length?["| "+cols.map(md).join(" | ")+" |","| "+cols.map(()=>"---").join(" | ")+" |",...rows.map(r=>"| "+r.map(md).join(" | ")+" |")]:["No matching results."])].join("\n")+"\n",mime:"text/markdown; charset=utf-8",ext:"md"};
 if(format==="html")return {text:"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; style-src 'unsafe-inline'\"><title>Git Insights report</title></head><body><h1>Git Insights report</h1><dl>"+context.map(([k,v])=>"<dt>"+escape(k)+"</dt><dd>"+escape(v)+"</dd>").join("")+"</dl><table><thead><tr>"+cols.map(c=>"<th>"+escape(c)+"</th>").join("")+"</tr></thead><tbody>"+rows.map(r=>"<tr>"+r.map(v=>"<td>"+escape(v)+"</td>").join("")+"</tr>").join("")+"</tbody></table></body></html>",mime:"text/html; charset=utf-8",ext:"html"};
 throw new JobError(400,"invalid_format");
}
