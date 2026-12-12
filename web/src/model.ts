import type { Repository, Section, Workspace } from "./types.ts";
export const sections: Section[] = ["overview","repositories","activity","contributors","hotspots","engineering","scans","settings"];
export const labels: Record<Section,string> = {overview:"Overview",repositories:"Repositories",activity:"Activity",contributors:"Contributors",hotspots:"Hotspots",engineering:"Engineering",scans:"Scans",settings:"Settings"};
export function parseRoute(hash: string): Section {
  const name = hash.replace(/^#\/?/, "").split("?")[0] as Section;
  return sections.includes(name) ? name : "overview";
}
export function chooseWorkspace(rows: Workspace[], preferred: string | null): string | null {
  return rows.find(row=>row.id===preferred)?.id ?? rows[0]?.id ?? null;
}
export function chooseRepository(rows: Repository[], preferred: number | null): number | null {
  return rows.find(row=>row.repository_id===preferred)?.repository_id ?? null;
}
export function filterRepositories(rows: Repository[], query: string): Repository[] {
  const needle = query.trim().toLowerCase();
  return rows.filter(r=>r.full_name.toLowerCase().includes(needle));
}
export function canManage(role: string | undefined): boolean { return role==="owner" || role==="member"; }
