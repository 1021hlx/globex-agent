// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { parseTrace, type CaseRow } from "../src/lib/evaluation";
import { rememberTrace, traceForRun } from "../src/lib/traceLinks";
import OnlineTraces from "../src/components/OnlineTraces";

const id = "a".repeat(32);
it("仅关联明确的有效标识，忽略正文和无效 ID", () => {
  const event = {case_id:"case",strategy:"s",sequence:1,repetition:0,monotonic_seconds:1, payload:{trace_id:id}};
  const row = {id:"case",original:"s",repetition:0} as CaseRow;
  expect(parseTrace(JSON.stringify(event),row)[0].traceId).toBeUndefined();
  expect(parseTrace(JSON.stringify({...event,correlation:{trace_id:id}}),row)[0].traceId).toBe(id);
  rememberTrace("run","0".repeat(32));
  expect(traceForRun("run")).toBeUndefined();
  rememberTrace("run",id);
  expect(traceForRun("run")).toBe(id);
  sessionStorage.clear();
});

it("按日查看、核验并筛选工具，不把缺失消耗当成零", async () => {
  const start="2026-12-24T15:55:30+08:00";
  const api=vi.fn(async (url:string)=>Response.json(url.includes("day=") ? {
    rows:[{id,start,ms:1000,session:"abc"}]} : {
    url:"https://cloud.langfuse.com/project/test/traces/"+id,
    nodes:[{id:"1",name:"run",kind:"SPAN",start,ms:1000},{id:"2",parent:"1",name:"product_search_tool",kind:"TOOL",start,ms:800}],
    audit:{trace_id:id,issues:["required_components_missing"],component_counts:{tool:1},cost_usd:null}
  }));
  vi.stubGlobal("fetch",api);
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true);
  const host=document.createElement("div"), root=createRoot(host);
  try {
    await act(async()=>root.render(<OnlineTraces initialTrace=""/>));
    expect(api.mock.calls[1][0]).toContain("trace_id="+id);
    expect(host.textContent).toContain("需核对");
    expect(host.textContent).toContain("费用 未知");
    expect(host.querySelector("a")?.href).toContain(id);
    const input=host.querySelector('[aria-label="筛选调用节点"]')!;
    await act(async()=>{
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value")!.set!.call(input,"工具");
      input.dispatchEvent(new Event("input",{bubbles:true}));
    });
    expect(host.querySelectorAll(".ev-chain > div")).toHaveLength(1);
    expect(host.textContent).toContain("上级 run");
  } finally { await act(async()=>root.unmount());vi.unstubAllGlobals(); }
});

it("同工具只作为参考，精确 ID 优先并定位真实行号", async () => {
  const {findEvidence, readReport} = await import("../src/lib/evaluation");
  const report = await readReport("run", async file=>file==="manifest.json"?JSON.stringify({
    run_id:"test",schema_version:"harness-eval-v1",synthetic:true,profile:"smoke",
    cases:["a","b"],strategies:["current"],repetitions:1,status:"completed"
  }):file==="results.json"?JSON.stringify(["a","b"].map(case_id=>({
    case_id,strategy:"current",repetition:0,evidence_trace:"traces/"+case_id+"-current-0.jsonl"
  }))):null);
  const result=await findEvidence({
    list:async()=>[report], report:async()=>report, trace:async(_,row)=>[
      {line:1,kind:"tool_result",label:"search",ms:10,status:"success"},
      {line:2,kind:"model_request",label:"",ms:12,status:"",traceId:row.id==="b"?id:undefined},
    ]
  },id,new Set(["search"]),new AbortController().signal);
  expect(result.matches.map(m=>[m.row.id,m.line,m.exact])).toEqual([["b",2,true],["a",1,false]]);
});
