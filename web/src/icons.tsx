import { LayoutGrid, BookOpen, Activity, Users, Flame, Terminal, Clock, Settings, Menu, Sun, Moon, Search, LockKeyhole, Globe, ChevronRight, GitBranch, Github, Heart, ArrowUpRight, LogOut, FileText } from "lucide-react";
const icons = {
 overview:LayoutGrid, reports:FileText, repositories:BookOpen, activity:Activity, contributors:Users, hotspots:Flame, engineering:Terminal, scans:Clock, settings:Settings, menu:Menu, sun:Sun, moon:Moon, search:Search, lock:LockKeyhole, public:Globe, arrow:ChevronRight, git:GitBranch, github:Github, heart:Heart, external:ArrowUpRight, logout:LogOut
};
export function Icon({name,size=16}:{name:string;size?:number}) {
 const Component=Object.hasOwn(icons,name)?icons[name as keyof typeof icons]:GitBranch;
 return <Component size={size} strokeWidth={1.75} aria-hidden="true"/>;
}
