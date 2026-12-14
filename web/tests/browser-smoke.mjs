// Local synthetic browser fixtures; never authenticate against a real deployment.
import {chromium} from "playwright";
import assert from "node:assert/strict";
const browser=await chromium.launch({headless:true});
const origin="http://127.0.0.1:4173";
const sha="a".repeat(40),w="1".repeat(32),other="2".repeat(32);
try{
 for(const viewport of [{width:1440,height:900},{width:390,height:844}]){
  const context=await browser.newContext({viewport,reducedMotion:"reduce",colorScheme:"light"});
  const page=await context.newPage();
  const errors=[];page.on("pageerror",error=>errors.push(error.message));
  let unauthorized=false,deleteCalled=false;
  await page.route("**/api/v1/**",async route=>{
   const path=new URL(route.request().url()).pathname;
   const json=(value,status=200)=>route.fulfill({status,contentType:"application/json",body:JSON.stringify(value)});
   if(path==="/api/v1/dashboard")return unauthorized?json({error:"authentication_required"},401):json({account:{id:1,login:"fixture"},workspaces:[{id:w,name:"Team",role:"owner"},{id:other,name:"Empty team",role:"viewer"}]});
   if(path==="/api/v1/workspaces/"+w+"/dashboard")return json({repositories:[{repository_id:8,installation_id:7,full_name:"fixture/private",private:true}],jobs:[{id:"3".repeat(32),repository_id:8,revision:sha,status:"succeeded",command:"overview",created_at:1700000000}]});
   if(path==="/api/v1/workspaces/"+other+"/dashboard")return json({repositories:[],jobs:[]});
   if(path.endsWith("/report"))return json({schema_version:1,command:"overview",scope:{resolved_revision:sha},shallow:false,result:{commits:7}});
   if(path==="/api/v1/account"&&route.request().method()==="DELETE"){
    assert.equal(route.request().postDataJSON().confirm,"DELETE");deleteCalled=true;unauthorized=true;return json({ok:true});
   }
   return json({error:"not_found"},404);
  });
  await page.goto(origin+"/");
  await page.getByRole("heading",{name:"Understand your Git history."}).waitFor();
  await page.goto(origin+"/signin");
  await page.getByRole("heading",{name:/Sign in to Git Insights|Welcome back/}).waitFor();
  await page.goto(origin+"/dashboard");
  await page.getByRole("heading",{name:"Overview",exact:true}).waitFor();
  await page.locator(".repo-row").filter({hasText:"fixture/private"}).waitFor();
  const mobile=viewport.width<760;
  if(mobile){
   await page.getByRole("button",{name:"Toggle navigation"}).click();
   await page.keyboard.press("Escape");
   assert.equal(await page.getByRole("button",{name:"Toggle navigation"}).getAttribute("aria-expanded"),"false");
   await page.getByRole("button",{name:"Toggle navigation"}).click();
  }
  await page.getByLabel("Workspace",{exact:true}).selectOption(other);
  if(mobile){await page.keyboard.press("Escape");assert.equal(await page.getByRole("button",{name:"Toggle navigation"}).getAttribute("aria-expanded"),"false");}
  await page.getByText("No repositories found",{exact:true}).waitFor();
  assert.equal(await page.locator(".repo-row").filter({hasText:"fixture/private"}).count(),0);
  await page.getByRole("button",{name:"Use dark theme"}).click();
  assert.equal(await page.locator("html").getAttribute("data-theme"),"dark");
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),"Page overflows viewport");
  if(mobile)await page.getByRole("button",{name:"Toggle navigation"}).click();
  await page.getByRole("button",{name:"Settings",exact:true}).click();
  await page.getByRole("heading",{name:"Privacy and data"}).waitFor();
  await page.getByRole("button",{name:"Delete account",exact:true}).click();
  assert.equal(await page.getByRole("button",{name:"Delete account",exact:true}).isEnabled(),false);
  await page.getByLabel("Type DELETE to confirm").fill("DELETE");
  await page.getByRole("button",{name:"Delete account",exact:true}).click();
  await page.getByRole("link",{name:"Continue with GitHub"}).waitFor();
  assert.equal(deleteCalled,true);
  assert.deepEqual(errors,[]);
  await context.close();
 }
 for(const viewport of [{width:1440,height:900},{width:390,height:844}]){
  const context=await browser.newContext({viewport,reducedMotion:"reduce",colorScheme:"light",acceptDownloads:true});
  const page=await context.newPage(),errors=[];
  page.on("pageerror",e=>errors.push(e.message));
  const job="3".repeat(32),run="4".repeat(32),repos=[{repository_id:8,installation_id:7,full_name:"fixture/private",private:true}];
  const summary={id:run,status:"completed",total:1,counts:{succeeded:1},created_at:1700000000};
  const report={schema_version:2,command:"comprehensive",scope:{resolved_revision:sha},shallow:false,context:{github_metadata:{full_name:"fixture/private"}},result:{sections:{overview:{status:"complete",source:"git",metrics:{commits:7,contributors:1,tracked_files:5}},security:{status:"partial",source:"git_tree",metrics:{findings:[{path:"<script>unsafe</script>",kind:"heuristic"}]}}},coverage:{status:"partial",not_collected:["advisories"]}}};
  let submitted=false;
  await page.route("**/api/v1/**",async route=>{
   const path=new URL(route.request().url()).pathname,method=route.request().method();
   const json=(value,status=200)=>route.fulfill({status,contentType:"application/json",body:JSON.stringify(value)});
   if(path==="/api/v1/dashboard")return json({account:{id:1,login:"fixture"},workspaces:[{id:w,name:"Team",role:"owner"}],features:{analysis_runs:true}});
   if(path.endsWith("/dashboard"))return json({repositories:repos,jobs:[{id:job,repository_id:8,revision:sha,status:"succeeded",command:"comprehensive",created_at:1700000000}]});
   if(path.endsWith("/analyses")&&method==="POST"){assert.equal(route.request().postDataJSON().mode,"all");submitted=true;return json({id:run},202);}
   if(path.endsWith("/analyses"))return json([summary]);
   if(path.endsWith("/analyses/"+run))return json({...summary,items:[{position:0,repository_id:8,full_name:"fixture/private",revision:sha,status:"succeeded",job_id:job}]});
   if(path.endsWith("/report"))return json(report);
   return json({error:"not_found"},404);
  });
  await page.goto(origin+"/dashboard");
  await page.getByRole("heading",{name:"Home",exact:true}).waitFor();
  const mobile=viewport.width<760;
  if(mobile)await page.getByRole("button",{name:"Toggle navigation"}).click();
  assert.equal(await page.getByRole("navigation",{name:"Main navigation"}).getByRole("button").count(),5);
  await page.getByRole("button",{name:"Repositories",exact:true}).click();
  await page.getByRole("button",{name:"Scan all connected"}).click();
  await page.getByRole("heading",{name:"Scans",exact:true}).waitFor();
  assert.equal(submitted,true);
  await page.getByRole("button",{name:"Read report",exact:true}).click();
  await page.getByRole("heading",{name:"Executive summary",exact:true}).waitFor();
  assert.equal(await page.locator(".document-content script").count(),0);
  const download=page.waitForEvent("download");
  await page.getByRole("button",{name:"Download Markdown"}).click();
  assert.equal((await download).suggestedFilename(),"git-insights.md");
  await page.getByRole("button",{name:"Generate portfolio report"}).click();
  await page.getByRole("heading",{name:"Portfolio analysis",exact:true}).waitFor();
  await page.getByRole("button",{name:"Use dark theme"}).click();
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),"V2 page overflows viewport");
  assert.deepEqual(errors,[]);
  await context.close();
 }
 console.log("Desktop and mobile Chromium smoke tests passed (legacy and V2).");
}finally{await browser.close();}
