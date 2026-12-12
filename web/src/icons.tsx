import type { ReactNode } from "react";
const paths: Record<string, ReactNode> = {
 overview:<><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></>,
 repositories:<><path d="M5 4h14v16H5a2 2 0 0 1 0-4h14M5 4v12"/><path d="M9 8h6"/></>,
 activity:<path d="M3 12h4l3-7 4 14 3-7h4"/>,
 contributors:<><circle cx="9" cy="8" r="3"/><path d="M3 20v-2a6 6 0 0 1 12 0v2M16 5a3 3 0 0 1 0 6m1 4a5 5 0 0 1 4 5"/></>,
 hotspots:<path d="M12 3c2 5-2 6 2 10 1-2 2-3 3-4 5 7 2 12-5 12-6 0-9-5-6-10 1-2 4-4 6-8Z"/>,
 engineering:<><path d="M4 5h16v14H4zM8 10l2 2-2 2m4 0h4"/></>,
 scans:<><circle cx="12" cy="12" r="8"/><path d="M12 7v5l3 2"/></>,
 settings:<><circle cx="12" cy="12" r="3"/><path d="M12 3v3m0 12v3M3 12h3m12 0h3M6 6l2 2m8 8 2 2M6 18l2-2m8-8 2-2"/></>,
 menu:<path d="M4 6h16M4 12h16M4 18h16"/>,
 sun:<><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l2 2m10 10 2 2M5 19l2-2M17 7l2-2"/></>,
 moon:<path d="M20 15a9 9 0 0 1-11-11 9 9 0 1 0 11 11Z"/>,
 search:<><circle cx="10" cy="10" r="6"/><path d="m15 15 5 5"/></>,
 lock:<><rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/></>,
 public:<><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a15 15 0 0 1 0 18 15 15 0 0 1 0-18Z"/></>,
 arrow:<path d="m9 6 6 6-6 6"/>,
 git:<><circle cx="6" cy="5" r="2"/><circle cx="18" cy="7" r="2"/><circle cx="6" cy="19" r="2"/><path d="M6 7v10m12-8v2a5 5 0 0 1-5 5H6"/></>
};
export function Icon({name,size=18}:{name:string;size?:number}) {return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]??paths.git}</svg>;}
