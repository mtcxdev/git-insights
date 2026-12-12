import {test} from "node:test";
import assert from "node:assert/strict";
import {chooseWorkspace,chooseRepository,filterRepositories,parseRoute,canManage} from "../src/model.ts";
test("invalid routes default to overview",()=>{assert.equal(parseRoute("#/unknown"),"overview");assert.equal(parseRoute("#/scans"),"scans");});
test("workspace selection uses authorized IDs",()=>{const rows=[{id:"a",name:"A",role:"owner" as const}];assert.equal(chooseWorkspace(rows,"missing"),"a");assert.equal(chooseWorkspace([],"a"),null);});
test("repository selection does not retain inaccessible IDs",()=>{assert.equal(chooseRepository([],42),null);});
test("repository search is literal and case-insensitive",()=>{const rows=[{repository_id:1,installation_id:2,full_name:"Owner/Repo",private:true}];assert.equal(filterRepositories(rows," repo ").length,1);assert.equal(filterRepositories(rows,".*").length,0);});
test("viewer cannot manage",()=>{assert.equal(canManage("viewer"),false);assert.equal(canManage("member"),true);assert.equal(canManage(undefined),false);});
