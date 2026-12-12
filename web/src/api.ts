import type { DashboardData, WorkspaceData } from "./types.ts";
export class ApiError extends Error {
  constructor(public status: number) { super("Request failed"); }
}
export async function getJson<T>(path: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(path, {signal, credentials:"same-origin", cache:"no-store", redirect:"error", headers:{Accept:"application/json"}});
  if (!response.ok) throw new ApiError(response.status);
  if (!response.headers.get("content-type")?.includes("application/json")) throw new ApiError(503);
  return response.json() as Promise<T>;
}
export const loadAccount = (signal: AbortSignal) => getJson<DashboardData>("/api/v1/dashboard",signal);
export const loadWorkspace = (id: string,signal: AbortSignal) => getJson<WorkspaceData>("/api/v1/workspaces/"+encodeURIComponent(id)+"/dashboard",signal);
