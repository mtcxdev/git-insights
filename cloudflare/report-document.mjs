// Passive document model shared by the native exporter and browser reader.
const object=v=>v!==null&&typeof v==="object"&&!Array.isArray(v);
export const humanize=v=>String(v).replaceAll("_"," ").replace(/^./,c=>c.toUpperCase());
export const scalar=v=>v===null||v===undefined?"Unavailable":typeof v==="boolean"?v?"Yes":"No":String(v);
const primitive=v=>v===null||["string","number","boolean","undefined"].includes(typeof v);
export function reportDocument(report){
 const blocks=[];
 const heading=(text,level=2)=>blocks.push({kind:"heading",level,text});
 const paragraph=text=>blocks.push({kind:"paragraph",text});
 const table=(columns,rows)=>{if(rows.length)blocks.push({kind:"table",columns,rows:rows.map(row=>row.map(scalar))});else paragraph("No matching records.");};
 function fields(value,depth=0){
  if(depth>5){paragraph("Nested data omitted. Download JSON for full evidence.");return;}
  if(Array.isArray(value)){
   if(value.every(primitive)){table(["Value"],value.map(v=>[v]));return;}
   if(value.every(v=>object(v)&&Object.values(v).every(primitive))){
    const keys=[...new Set(value.flatMap(v=>Object.keys(v)))];table(keys.map(humanize),value.map(v=>keys.map(k=>v[k])));return;
   }
   for(const v of value)fields(v,depth+1);return;
  }
  if(!object(value)){paragraph(scalar(value));return;}
  const simple=Object.entries(value).filter(([,v])=>primitive(v));
  if(simple.length)table(["Metric","Value"],simple.map(([k,v])=>[humanize(k),v]));
  for(const [key,v] of Object.entries(value).filter(([,v])=>!primitive(v))){heading(humanize(key),3);fields(v,depth+1);}
 }
 const meta=report.context?.github_metadata??{},scope=report.scope??{},result=report.result;
 heading(report.command==="comprehensive"?"Repository analysis":"Git Insights — "+humanize(report.command??"Report"),1);
 paragraph(meta.full_name??"Repository snapshot");
 table(["Snapshot","Value"],[["Revision",scope.resolved_revision??report.head],["History since",scope.since??"All available dates"],["History until",scope.until??"Latest scanned commit"],["Shallow history",report.shallow??null]]);
 if(report.schema_version===2&&object(result?.sections)){
  heading("Executive summary");
  const overview=result.sections.overview?.metrics??{};
  if(Number.isSafeInteger(overview.commits)&&Number.isSafeInteger(overview.contributors))paragraph("The scanned history contains "+overview.commits+" commits from "+overview.contributors+" recorded contributors.");
  else paragraph("Commit and contributor totals are unavailable.");
  paragraph("Evidence coverage: "+scalar(result.coverage?.status)+". This is a deterministic report; AI interpretation is not included.");
  if(overview.contributors===1&&overview.commits>0)paragraph("One recorded contributor accounts for the scanned history. Review knowledge concentration and documentation; this is not an assessment of individual performance.");
  for(const [key,section] of Object.entries(result.sections)){
   heading(humanize(key));paragraph("Evidence: "+scalar(section.status)+(section.reason?" · "+humanize(section.reason):"")+" · "+scalar(section.source));
   if(section.metrics!==null&&section.metrics!==undefined)fields(section.metrics);
   else paragraph("No verified metrics available.");
  }
  heading("Analysis limitations");
  paragraph("Static findings are indicators, not confirmed defects. Test or deployment execution is not inferred from file presence.");
  fields(result.coverage?.not_collected??[]);
 }else{heading("Results");fields(result);}
 return blocks;
}
// Escape markup metacharacters without escaping ordinary punctuation or underscores in generated labels.
export const markdownCell=v=>Array.from(scalar(v),c=>("&<>|\\[]!*_#~".includes(c)||c.charCodeAt(0)===96||c.charCodeAt(0)<32||c.charCodeAt(0)===127)?"&#"+c.charCodeAt(0)+";":c).join("");
export const htmlCell=v=>scalar(v).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
export function documentMarkdown(blocks){
 return blocks.map(b=>b.kind==="heading"?"#".repeat(b.level)+" "+markdownCell(b.text):b.kind==="paragraph"?markdownCell(b.text):["| "+b.columns.map(markdownCell).join(" | ")+" |","| "+b.columns.map(()=>"---").join(" | ")+" |",...b.rows.map(row=>"| "+row.map(markdownCell).join(" | ")+" |")].join("\n")).join("\n\n")+"\n";
}
export function documentHtml(blocks){
 return "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'\"><title>Git Insights report</title><style>body{font:16px system-ui;max-width:960px;margin:40px auto;padding:0 20px;color:#202020;line-height:1.6}table{border-collapse:collapse;width:100%}td,th{padding:9px;border-bottom:1px solid #ddd;text-align:left;overflow-wrap:anywhere}section{overflow:auto}h2{margin-top:2em}</style></head><body>"+blocks.map(b=>b.kind==="heading"?"<h"+b.level+">"+htmlCell(b.text)+"</h"+b.level+">":b.kind==="paragraph"?"<p>"+htmlCell(b.text)+"</p>":"<section><table><thead><tr>"+b.columns.map(v=>"<th scope='col'>"+htmlCell(v)+"</th>").join("")+"</tr></thead><tbody>"+b.rows.map(row=>"<tr>"+row.map(v=>"<td>"+htmlCell(v)+"</td>").join("")+"</tr>").join("")+"</tbody></table></section>").join("")+"</body></html>";
}
