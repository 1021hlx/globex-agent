// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { QualityDashboard, TraceQuality } from "../src/components/OnlineQuality";

const trace="a".repeat(32);
const host=document.createElement("div");
let root:ReturnType<typeof createRoot>;
beforeEach(()=>{
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true);
  root=createRoot(host);
  document.body.append(host);
});
afterEach(async()=>{await act(async()=>root.unmount());host.remove();vi.unstubAllGlobals();});

it("缺少检索证据、云端异常和真实 0 分分别呈现",async()=>{
  const props={locateSpan:vi.fn(),spans:new Set<string>()};
  await act(async()=>root.render(<TraceQuality {...props} detail={{score_error:true}}/>));
  expect(host.textContent).toContain("评分服务暂不可用");
  expect(host.textContent).toContain("无检索或重排证据");
  await act(async()=>root.render(<TraceQuality {...props} detail={{scores:{"eval.score":[0],"eval.p0_pass":[0]}}}/>));
  expect(host.textContent).toContain("综合评分0");
  expect(host.textContent).toContain("P0未通过");
  expect(host.textContent).toContain("任务结果未评测");
});

it("人工标记历史 Trace 时重新核对 ID，不提交评分",async()=>{
  const post=vi.fn(async (_:string, opts:RequestInit)=>Response.json({cases:opts.method==="POST"?[{status:"unreviewed"}]:[]}));
  vi.stubGlobal("fetch",post);
  await act(async()=>root.render(<TraceQuality detail={{scores:{}}} traceId={trace} locateSpan={vi.fn()} spans={new Set()}/>));
  await act(async()=>host.querySelector("button")!.click());
  expect(post.mock.calls[0][0]).toBe("/commerce/evaluation-traces?trace_id="+trace+"&manual=true");
  expect(post.mock.calls[0][1].body).toBeUndefined();
  expect(host.textContent).toContain("1 待审核");
});

it("区分融合和重排，切换原始顺序并跳转准确 Trace",async()=>{
  const open=vi.fn();
  const row={score:0.02,rerank:0.95,bm25:2,vector:0.89,outcome:"outside",final:null};
  const search={time:"2026-12-24T18:00:00+08:00",id:"x",trace_id:trace,strategy:"hybrid_rerank",state:"applied",
    span:"ab",top_k:1,candidates:2,hits:1,filtered:[],signals:["rank_exit"],dropped:["P0001"],
    rows:[{...row,product:"P0001",before:1,after:2,rerank:0.7},{...row,product:"P0002",before:2,after:1,final:1}]};
  vi.stubGlobal("fetch",vi.fn(async()=>Response.json({rows:[search]})));
  await act(async()=>root.render(<QualityDashboard mode="searches" openTrace={open}/>));
  expect(host.querySelector("tbody td")?.textContent).toBe("P0002");
  expect(host.textContent).toContain("融合分 RRF");
  expect(host.textContent).toContain("↓ 1");
  await act(async()=>host.querySelector<HTMLButtonElement>("details button")!.click());
  expect(host.querySelector("tbody td")?.textContent).toBe("P0001");
  host.querySelector<HTMLButtonElement>(".ev-link")!.click();
  expect(open).toHaveBeenCalledWith(trace);
});

it("审核必须填写理由和明确决议，只发送本地判定字段",async()=>{
  const item={id:"a".repeat(64),status:"unreviewed",evidence:{time:"2026-12-24T12:00:00",trace_id:trace,signals:["empty"]}};
  const mock=vi.fn(async (_:string,opts:RequestInit)=>Response.json(opts.method==="POST"?{saved:true}:{rows:[item]}));
  vi.stubGlobal("fetch",mock);
  await act(async()=>root.render(<QualityDashboard mode="cases" openTrace={vi.fn()}/>));
  const form=host.querySelector("form")!;
  expect(form.checkValidity()).toBe(false);
  form.querySelector<HTMLInputElement>("[name=reviewer]")!.value="reviewer";
  form.querySelector<HTMLInputElement>("[name=note]")!.value="无需检索";
  form.querySelector("select")!.value="reject";
  await act(async()=>form.requestSubmit());
  expect(mock.mock.calls[1][0]).toBe("/commerce/evaluation-quality/review");
  expect(JSON.parse(String(mock.mock.calls[1][1].body))).toEqual({id:item.id,reviewer:"reviewer",note:"无需检索",decision:"reject"});
});
