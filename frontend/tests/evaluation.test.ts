import { describe, expect, it } from "vitest";
import { folderReports, parseTrace, readReport } from "../src/lib/evaluation";
import { evaluationIndex } from "../evaluationPlugin";
import { mkdtemp, realpath, rm, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { tmpdir } from "node:os";

const manifest = {
  run_id: "test-01", schema_version: "harness-eval-v1", synthetic: true, profile: "cross_version",
  cases: ["cart"], strategies: ["current", "candidate"], comparison_strategies: ["current", "current"],
  repetitions: 1, status: "completed", secret: "PRIVATE",
};
const row = {
  case_id: "cart", strategy: "candidate", repetition: 0, passed: false, checks: { latest_lookup: false },
  evidence_trace: "traces/candidate-cart-current-0.jsonl",
  transcript: "PRIVATE", usage: [{ input_tokens: 0, model_execution: { identity: "PRIVATE" } }],
};
const event = {
  case_id: "cart", strategy: "current", repetition: 0, sequence: 1, monotonic_seconds: 20,
  kind: "tool_result", payload: { tool: "search", arguments: "PRIVATE", result: "PRIVATE" },
};
function report(rows: unknown[], meta = manifest) {
  return readReport("local", async name => {
    if (name === "manifest.json") return JSON.stringify(meta);
    if (name === "results.json") return JSON.stringify(rows);
    return null;
  });
}

describe("评测中心", () => {
  it("对照报告保留原策略和行号，仅返回事件摘要，未知 usage 不补零", async () => {
    const run = await report([row]);
    const text = [event, { ...event, sequence: 2, monotonic_seconds: 21.125 }].map(e => JSON.stringify(e)).join("\n");
    const events = parseTrace(text, run.rows[0]);
    expect(run.complete).toBe(false);
    expect(run.rows[0]).toMatchObject({ original: "current", trace: row.evidence_trace, usage: [{ input: 0, output: null }] });
    expect(events[1]).toMatchObject({ line: 2, ms: 1125, label: "search" });
    expect(JSON.stringify({ run, events })).not.toContain("PRIVATE");
    for (const bad of [{ strategy: "candidate" }, { repetition: 1 }, { case_id: "other" }, { sequence: 2 }])
      expect(() => parseTrace(JSON.stringify({ ...event, ...bad }), run.rows[0])).toThrow();
  });
  it("拒绝非合成清单、重复场景与越界路径", async () => {
    await expect(report([], { ...manifest, synthetic: false })).rejects.toThrow();
    await expect(report([row, row])).rejects.toThrow();
    const run = await report([{ ...row, evidence_trace: "../outside.jsonl" }]);
    expect(run.rows[0].trace).toBe("");
  });
  it("只读索引不接受文件路径，契约失败允许结果为空", async () => {
    // Windows 临时目录可能是 8.3 短路径，索引要求可信根目录使用规范路径。
    const root = await mkdtemp(join(await realpath(tmpdir()), "globex-eval-test-"));
    try {
      await writeFile(join(root, "manifest.json"), JSON.stringify({ ...manifest, status: "failed", error: "contract_checks_failed" }));
      await writeFile(join(root, "results.json"), "[]");
      const api = evaluationIndex(root);
      const [item] = await api.list();
      await expect(api.load("../other", null)).rejects.toThrow();
      expect(await api.load(item.key, null)).toMatchObject({ status: "failed", rows: [], error: "contract_checks_failed" });
    } finally {
      await rm(root, { recursive: true });
    }
  });
  it("选择目录时按父目录隔离同名文件", async () => {
    const file = (path: string, data: unknown) => ({ webkitRelativePath: path, size: 500, text: async () => JSON.stringify(data) }) as File;
    const source = folderReports([file("A/manifest.json", manifest), file("B/results.json", [row]),
      file("A/results.json", []), file("B/manifest.json", { ...manifest, run_id: "test-02" })]);
    expect((await source.list()).map(h => h.id)).toEqual(["test-02", "test-01"]);
    expect((await source.report("A/")).rows).toHaveLength(0);
    expect((await source.report("B/")).rows).toHaveLength(1);
  });
});
