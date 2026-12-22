// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import EvaluationWorkspace from "../src/components/EvaluationWorkspace";
import { readReport, type EvaluationSource } from "../src/lib/evaluation";

it("按身份配对、查看失败事件，切换报告后不残留 Trace", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.createElement("div");
  const root = createRoot(host);
  const makeReport = (key: string, failed: boolean) => readReport(key, async path => {
    if (path === "manifest.json") return JSON.stringify({
      schema_version: "harness-eval-v1", synthetic: true, run_id: key, cases: ["sku"], repetitions: 1,
      strategies: ["current", "candidate"], profile: "smoke",
      status: failed ? "failed" : "completed", error: failed ? "contract_checks_failed" : null,
    });
    if (path === "results.json") return JSON.stringify(failed ? [] : ["candidate", "current"].map(strategy => ({
      case_id: "sku", strategy, repetition: 0, passed: strategy === "current", elapsed_ms: strategy === "current" ? 1000 : 1200,
      evidence_trace: "traces/sku-" + strategy + "-0.jsonl",
    })));
    return null;
  });
  const reports = await Promise.all([makeReport("a", false), makeReport("b", true)]);
  const source: EvaluationSource = {
    list: async () => reports, report: async key => reports.find(item => item.key === key)!,
    trace: async () => [{ line: 1, kind: "tool_result", label: "product_search_tool", ms: 0, status: "error" }],
  };
  async function click(selector: string) {
    await act(async () => host.querySelector<HTMLElement>(selector)!.click());
  }
  try {
    await act(async () => root.render(<EvaluationWorkspace initialSource={source} />));
    await click('input[type="checkbox"]');
    expect(host.querySelectorAll("tbody tr")).toHaveLength(1);
    await click(".ev-tabs button:nth-child(2)");
    expect(host.textContent).toContain("+200 ms");
    await click("td:nth-child(3) button");
    expect(host.textContent).toContain("traces/sku-candidate-0.jsonl:1");
    expect(host.textContent).toContain("product_search_tool");
    await act(async () => {
      const select = host.querySelector("select")!;
      select.value = "b";
      select.dispatchEvent(new Event("change", { bubbles: true }));
    });
    expect(host.textContent).toContain("安全契约未通过");
    expect(host.textContent).not.toContain("product_search_tool");
  } finally {
    await act(async () => root.unmount());
    vi.unstubAllGlobals();
  }
});
