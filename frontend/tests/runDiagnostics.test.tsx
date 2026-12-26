// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import EvaluationWorkspace from "../src/components/EvaluationWorkspace";
import { readReport } from "../src/lib/evaluation";

async function report(complete = true, verified = true, missing = false, zero = false) {
  const files: Record<string, unknown> = {
    "manifest.json": {schema_version:"harness-eval-v1", synthetic:true, run_id:"demo", status:"completed",
      cases:["a","b"], strategies:["current"], repetitions:1,
      pricing:{verified, source:"private", verified_at:"2026",currency:"USD"}},
    "results.json": ["a","b"].map((id,i)=>({case_id:id,strategy:"current",repetition:0,passed:!zero && i===0,
      usage:[{input_tokens:missing && i ? null : 10,output_tokens:0,
        prompt_cache:{reported_cost:missing && i ? null : .025}}]})),
    "summary.json": {matrix_complete:complete,strategies:{current:{
      runs:2,passed:zero ? 0 : 1,physical_model_calls:2,coverage_complete:true,scenario_p95_ms:2400,
      reported_cost:{known:2,unknown:0,total:.05},total_tokens:{known:2,unknown:0,total:20},
    }}},
  };
  return (await readReport("demo",async name=>JSON.stringify(files[name]))).performance[0];
}

it("策略按通过数分摊失败开销，不用未验证计费或不完整用量代替总计",async()=>{
  expect(await report()).toMatchObject({successRate:.5, costPerSuccess:.05, tokens:20, p95:2400});
  expect(await report(false)).toMatchObject({successRate:null, costPerSuccess:null, tokens:null, p95:null});
  expect((await report(true,false)).costPerSuccess).toBeNull();
  expect(await report(true,true,true)).toMatchObject({known:1, tokens:null, costPerSuccess:null});
  expect((await report(true,true,false,true)).costPerSuccess).toBeNull();
});

it("教学运行观测按执行方式切换，资源变化保留真实零值，失败刷新保留上次结果",async()=>{
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true);
  const host=document.createElement("div");
  const root=createRoot(host);
  const all={turns:1,completed:1,errors:0,waiting:0,cancelled:0,search_turns:1,card_turns:1,
    first_card_p95_ms:220,elapsed_p95_ms:1000,tokens:0,known_tokens:1,cost_usd:null,known_costs:0,
    quote_turns:1,batches:1,batches_p95:1,sku_count:2,duplicates:0,quote_errors:0,tool_errors:0};
  const get=vi.fn().mockResolvedValueOnce(Response.json({
    window:{capacity:1000,all,direct:all,delegated:{turns:0}},
    history:[{at:1000,values:{events:0}},{at:2000,values:{events:30}}],
  })).mockResolvedValueOnce(new Response("",{status:503}));
  vi.stubGlobal("fetch",get);
  async function click(selector:string) {
    await act(async()=>host.querySelector<HTMLButtonElement>(selector)!.click());
  }
  try {
    await act(async()=>root.render(<EvaluationWorkspace initialSource={null}/>));
    await click(".diag-mode");
    expect(get).toHaveBeenCalledWith("/commerce/evaluation-quality/diagnostics",
      expect.objectContaining({headers:{"X-Globex-Eval":"read"},credentials:"omit"}));
    expect(host.textContent).toContain("0.220 秒");
    expect(host.textContent).toContain("模型费用未知");
    expect(host.textContent).toContain("实际 Token0");
    expect(host.textContent).toContain("+30");
    await click(".run-diag nav button:last-child");
    expect(host.textContent).toContain("暂无回合样本");
    await click(".run-diag header button");
    expect(host.textContent).toContain("当前保留上次结果");
    expect(host.textContent).toContain("+30");
  } finally {
    await act(async()=>root.unmount());
    vi.unstubAllGlobals();
  }
});
