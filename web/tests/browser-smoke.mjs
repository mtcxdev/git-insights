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
 console.log("Desktop and mobile Chromium smoke tests passed.");
}finally{await browser.close();}
