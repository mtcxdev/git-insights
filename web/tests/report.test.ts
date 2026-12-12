import {test} from "node:test";import assert from "node:assert/strict";import {availableJobs,isReport,filterRows,chartRows} from "../src/report-model.ts";
const job={id:"one",repository_id:1,revision:"abc",created_at:1,status:"succeeded" as const,command:"activity"};
test("report must match immutable revision and command",()=>{const report={schema_version:1,command:"activity",scope:{resolved_revision:"abc"},shallow:false,result:[]};assert.equal(isReport(report,job,"activity"),true);assert.equal(isReport({...report,scope:{resolved_revision:"wrong"}},job,"activity"),false);});
test("completed jobs only",()=>assert.deepEqual(availableJobs([job,{...job,id:"two",status:"failed"}],"activity"),[job]));
test("filter and chart validate data",()=>{assert.equal(filterRows([{name:"Alice"}],"alice").length,1);assert.equal(chartRows([{n:0},{n:-1},{n:"2"},{n:Infinity}],"n").length,1);});
