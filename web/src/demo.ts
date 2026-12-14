import type { DashboardData, WorkspaceData } from "./types.ts";
// Explicit preview mode only; no real account or repository information.
export const demoAccount: DashboardData = {account:{id:1,login:"preview"},workspaces:[{id:"demo",name:"Example workspace",role:"owner"},{id:"empty",name:"Empty workspace",role:"viewer"}]};
export const demoWorkspace: WorkspaceData = {repositories:[
  {repository_id:1,installation_id:1,full_name:"example/web-app",private:false},
  {repository_id:2,installation_id:1,full_name:"example/service",private:true},
  {repository_id:3,installation_id:1,full_name:"example/design-system",private:false}
],jobs:[{id:"demo-comprehensive",repository_id:1,revision:"a1b2c3d".padEnd(40,"0"),status:"succeeded",command:"comprehensive",created_at:1797000001},{id:"demo-1",repository_id:1,revision:"a1b2c3d".padEnd(40,"0"),status:"succeeded",command:"overview",created_at:1797000000},{id:"demo-2",repository_id:2,revision:"c3d4e5f".padEnd(40,"0"),status:"queued",created_at:1797001000}, ...["activity","contributors","hotspots","engineering"].map(command=>({id:"demo-"+command,repository_id:1,revision:"a1b2c3d".padEnd(40,"0"),status:"succeeded" as const,command,created_at:1797000000}))]};
