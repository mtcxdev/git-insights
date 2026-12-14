import {useState} from "react";
import {documentMarkdown,documentHtml} from "../../cloudflare/report-document.mjs";
import type {Block} from "../../cloudflare/report-document.mjs";
function downloadText(value:string,filename:string,type:string){
 const url=URL.createObjectURL(new Blob([value],{type}));const a=document.createElement("a");a.href=url;a.download=filename;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function EvidenceTable({block}:{block:Extract<Block,{kind:"table"}>}){
 const [page,setPage]=useState(0);const pages=Math.max(1,Math.ceil(block.rows.length/20));const current=Math.min(page,pages-1);
 return <><div className="table-scroll document-table"><table><thead><tr>{block.columns.map((v,i)=><th key={i} scope="col">{v}</th>)}</tr></thead><tbody>{block.rows.slice(current*20,current*20+20).map((row,i)=><tr key={i}>{row.map((v,j)=><td key={j}>{v}</td>)}</tr>)}</tbody></table></div>{pages>1&&<div className="report-pagination"><button disabled={!current} onClick={()=>setPage(current-1)}>Previous</button><span>{current+1} / {pages}</span><button disabled={current+1>=pages} onClick={()=>setPage(current+1)}>Next</button></div>}</>;
}
export function DocumentView({blocks,name="git-insights"}:{blocks:Block[];name?:string}){
 const [anchor,setAnchor]=useState<HTMLDivElement|null>(null);
 return <article className="document-reader"><div className="document-actions"><button className="button secondary-button" onClick={()=>downloadText(documentMarkdown(blocks),name+".md","text/markdown")}>Download Markdown</button><button className="button secondary-button" onClick={()=>downloadText(documentHtml(blocks),name+".html","text/html")}>HTML</button></div><div className="document-layout"><nav className="document-toc" aria-label="Report contents"><strong>Contents</strong>{blocks.map((b,i)=>b.kind==="heading"&&b.level===2?<button key={i} onClick={()=>anchor?.querySelector('[data-evidence="'+i+'"]')?.scrollIntoView({block:"start"})}>{b.text}</button>:null)}</nav><div className="document-content" ref={setAnchor}>{blocks.map((b,i)=>b.kind==="heading"?b.level===1?<h2 className="document-title" key={i}>{b.text}</h2>:b.level===2?<h3 data-evidence={i} key={i}>{b.text}</h3>:<h4 key={i}>{b.text}</h4>:b.kind==="paragraph"?<p key={i}>{b.text}</p>:<EvidenceTable key={i} block={b}/>)}</div></div></article>;
}
