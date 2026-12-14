import {test} from "node:test";
import assert from "node:assert/strict";
// @ts-ignore JS Pages Function is exercised directly with mocked service bindings.
import {onRequest} from "../functions/[[path]].js";
const origin="https://git-insights.pages.dev";
test("dashboard document requires a validated browser session",async()=>{
 for(const status of [401,403,503,204]){
  let served=false;
  const r=await onRequest({request:new Request(origin+"/dashboard",{headers:{Cookie:"__Host-gi_session=fixture"}}),env:{GI_AUTH:{fetch:async(req:Request)=>{assert.equal(new URL(req.url).pathname,"/auth/session");assert.equal(req.headers.get("Cookie"),"__Host-gi_session=fixture");return new Response(null,{status});}}},next:async()=>{served=true;return new Response("dashboard");}});
  assert.equal(served,status===204);assert.equal(r.status,status===204?200:status===503?503:302);
  assert.equal(r.headers.get("Cache-Control"),"no-store");
 }
});
test("preview origins and unavailable auth fail closed",async()=>{let served=false;const next=async()=>{served=true;return new Response("dashboard");};assert.equal((await onRequest({request:new Request("https://preview.git-insights.pages.dev/dashboard"),env:{},next})).status,404);assert.equal((await onRequest({request:new Request(origin+"/dashboard"),env:{},next})).status,503);assert.equal(served,false);});

test("authorized dashboard gets explicit browser security headers",async()=>{
 const r=await onRequest({request:new Request(origin+"/dashboard"),env:{GI_AUTH:{fetch:async()=>new Response(null,{status:204})}},next:async()=>new Response("dashboard")});
 assert.equal(r.headers.get("X-Frame-Options"),"DENY");assert.ok(r.headers.get("Content-Security-Policy")?.includes("frame-ancestors 'none'"));assert.ok(r.headers.get("Permissions-Policy")?.includes("camera=()"));
});
