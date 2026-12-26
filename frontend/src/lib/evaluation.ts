import { validTrace } from "./traceLinks";
// 开发服务与浏览器目录选择器共用解析规则。绝不透传消息、参数、工具结果或整个清单。
type Fields = Record<string, unknown>;
const fields = (v: unknown): Fields => v && typeof v === "object" && !Array.isArray(v) ? v as Fields : {};
const list = (v: unknown): unknown[] => Array.isArray(v) ? v : [];
const tag = (v: unknown) => typeof v === "string" && /^[a-zA-Z0-9_.:-]{1,128}$/.test(v) ? v : "";
const count = (v: unknown) => typeof v === "number" && Number.isFinite(v) && v >= 0 ? v : null;
const flag = (v: unknown) => typeof v === "boolean" ? v : null;
const digest = (v: unknown) => typeof v === "string" && /^[a-f0-9]{64}$/.test(v) ? v.slice(0, 12) : "";
export const maxReportBytes = 64 * 1024 * 1024;
export type ReadEvidence = (name: string) => Promise<string | null>;

export function readHeader(key: string, raw: unknown) {
  const m = fields(raw);
  if (m.schema_version !== "harness-eval-v1" || m.synthetic !== true || !tag(m.run_id)) return null;
  return { key, id: tag(m.run_id), profile: tag(m.profile), status: tag(m.status), model: tag(m.model) };
}
export type RunHeader = NonNullable<ReturnType<typeof readHeader>>;

export function orderRuns(runs: RunHeader[]) {
  return runs.sort((a, b) => Number(b.status === "running") - Number(a.status === "running")
    || b.id.replace(/^compare-/, "").localeCompare(a.id.replace(/^compare-/, "")));
}

function identity(raw: unknown) {
  const row = fields(raw);
  const id = tag(row.case_id), strategy = tag(row.strategy), repetition = count(row.repetition);
  if (!id || !strategy || repetition === null || !Number.isInteger(repetition)) throw Error("场景标识无效");
  return { id, strategy, repetition, key: JSON.stringify([id, strategy, repetition]) };
}

function sample(raw: unknown) {
  const u = fields(raw);
  return { kind: tag(u.kind), input: count(u.input_tokens), output: count(u.output_tokens),
    cost: count(fields(u.prompt_cache).reported_cost), ms: count(u.elapsed_ms) };
}

export async function readReport(key: string, read: ReadEvidence) {
  const json = async (file: string) => JSON.parse(await read(file) ?? "null") as unknown;
  const m = fields(await json("manifest.json"));
  const header = readHeader(key, m);
  if (!header) throw Error("无效的 Harness 报告");
  const cross = header.profile === "cross_version";
  const strategies = list(m.strategies).map(tag);
  const cases = new Set(list(m.cases).map(tag));
  const repeats = count(m.repetitions);
  if (!strategies.length || !repeats || !Number.isInteger(repeats)) throw Error("运行配置不完整");
  const rawRows = await json("results.json");
  if (!Array.isArray(rawRows) && header.status !== "running") throw Error("缺少场景结果");
  const seen = new Set<string>();
  const rows = list(rawRows).map(raw => {
    const row = fields(raw), ref = identity(raw);
    const index = strategies.indexOf(ref.strategy);
    if (!cases.has(ref.id) || index < 0 || ref.repetition >= repeats || seen.has(ref.key))
      throw Error("场景与运行清单不一致");
    seen.add(ref.key);
    const original = cross ? tag(list(m.comparison_strategies)[index]) : ref.strategy;
    const name = (cross ? ref.strategy + "-" : "") + [ref.id, original, ref.repetition].join("-");
    const path = "traces/" + name + ".jsonl";
    const checks = Object.entries(fields(row.checks)).filter(([k]) => tag(k))
      .map(([label, value]) => ({ label, passed: flag(value) }));
    return {
      ...ref, original, trace: original && row.evidence_trace === path ? path : "",
      layer: tag(row.layer), passed: flag(row.passed), error: tag(row.error), ms: count(row.elapsed_ms),
      checks, usage: list(row.usage).map(sample),
    };
  });
  const summary = fields(await json("summary.json"));
  const contracts = fields(m.contracts);
  const gates = Object.entries(fields(summary.gates)).filter(([k]) => tag(k)).map(([strategy, value]) => {
    const gate = fields(value);
    // 只接收评测器生成的短原因，不展示异常正文或地址。
    const reasons = list(gate.reasons).filter((v): v is string =>
      typeof v === "string" && /^[\u4e00-\u9fffA-Za-z0-9 ，、%（）/]{1,100}$/.test(v));
    return { strategy, status: tag(gate.status), reasons };
  });
  const active = header.status === "running" ? await json("active.json") : null;
  const expected = cases.size * strategies.length * repeats;
  const complete = rows.length === expected && summary.matrix_complete === true;
  const pricing = fields(m.pricing);
  const currency = pricing.verified === true && pricing.source && pricing.verified_at &&
    typeof pricing.currency === "string" && /^[A-Z]{3}$/.test(pricing.currency) ? pricing.currency : null;
  const performance = strategies.map(strategy => {
    const group = rows.filter(row => row.strategy === strategy);
    const totals = fields(fields(summary.strategies)[strategy]);
    const passed = group.filter(row => row.passed === true).length;
    const usage = group.flatMap(row => row.usage);
    const calls = usage.length;
    const known = usage.filter(u => u.input !== null && u.output !== null).length;
    const finished = complete && header.status === "completed" && group.length > 0 &&
      group.every(row => row.passed !== null);
    const consistent = finished && totals.coverage_complete === true &&
      totals.runs === group.length && totals.passed === passed && totals.physical_model_calls === calls;
    function total(field: string, samples: (number | null)[]) {
      const measure = fields(totals[field]);
      if (!consistent || !calls || group.some(row => !row.usage.length) ||
          measure.unknown !== 0 || measure.known !== calls || samples.includes(null)) return null;
      const reported = count(measure.total);
      const sum = samples.reduce<number>((n,v) => n + Number(v), 0);
      // 浮点金额累加顺序可能不同。账本与汇总不符时不展示总计。
      return reported !== null && Number.isFinite(sum) &&
        Math.abs(reported - sum) <= Math.max(reported, sum) * 1e-10 ? reported : null;
    }
    const cost = currency ? total("reported_cost", usage.map(u => u.cost)) : null;
    const tokens = total("total_tokens", usage.map(u =>
      u.input === null || u.output === null ? null : u.input + u.output));
    return { strategy, passed, runs: group.length, successRate: finished ? passed / group.length : null,
      calls, known, tokens,
      p95: consistent ? count(totals.scenario_p95_ms) : null, currency,
      costPerSuccess: cost !== null && passed > 0 ? cost / passed : null };
  });
  return {
    ...header, strategies, expected, rows, gates, performance, error: tag(m.error),
    active: active ? identity(active) : null,
    complete,
    sources: (cross ? list(m.comparison_sources) : [fields(m.source).sha256]).map(digest),
    contracts: { passed: flag(contracts.passed), ok: count(contracts.passed_count),
      total: count(contracts.tests), skipped: count(contracts.skipped) },
  };
}

export type EvaluationRun = Awaited<ReturnType<typeof readReport>>;
export type CaseRow = EvaluationRun["rows"][number];

export function parseTrace(text: string, row: CaseRow) {
  let start = 0;
  return text.trimEnd().split(/\r?\n/).map((line, index) => {
    const event = fields(JSON.parse(line)), payload = fields(event.payload);
    const time = count(event.monotonic_seconds);
    if (event.case_id !== row.id || event.strategy !== row.original || event.repetition !== row.repetition
      || event.sequence !== index + 1 || time === null) throw Error("Trace 与场景不匹配");
    if (index === 0) start = time;
    const id = fields(event.correlation).trace_id;
    const link: {traceId?: string} = validTrace(id) ? {traceId: id} : {};
    return { ...link, line: index + 1, ms: Math.round((time - start) * 1000), kind: tag(event.kind),
      label: tag(payload.tool) || tag(event.call_kind), status: tag(payload.state) || tag(payload.protocol_status) };
  });
}

export type EvaluationSource = {
  list(): Promise<RunHeader[]>;
  report(key: string): Promise<EvaluationRun>;
  trace(key: string, row: CaseRow): Promise<ReturnType<typeof parseTrace>>;
};

async function request<T>(key?: string, row?: CaseRow): Promise<T> {
  const params = new URLSearchParams();
  if (key) params.set("run", key);
  if (row) params.set("case", row.key);
  const response = await fetch("/__evaluations?" + params, {
    headers: { "X-Globex-Eval": "read" }, cache: "no-store", credentials: "omit",
  });
  if (!response.ok || !response.headers.get("content-type")?.includes("application/json")) throw Error();
  return response.json();
}

export const teachingReports: EvaluationSource = {
  list: () => request(), report: key => request(key), trace: (key, row) => request(key, row),
};

// 用户选择的文件只在当前页面内存中解析，不发送到服务端。
export function folderReports(files: File[]): EvaluationSource {
  const byPath = new Map(files.map(f => [f.webkitRelativePath, f]));
  const reader = (key: string): ReadEvidence => async name => {
    const file = byPath.get(key + name);
    if (!file) return null;
    if (file.size > maxReportBytes) throw Error("文件过大");
    return file.text();
  };
  return {
    async list() {
      const runs: RunHeader[] = [];
      for (const path of byPath.keys()) {
        if (!path.endsWith("/manifest.json")) continue;
        const key = path.slice(0, -"manifest.json".length);
        const run = readHeader(key, JSON.parse(await reader(key)("manifest.json") ?? "null"));
        if (run) runs.push(run);
      }
      return orderRuns(runs);
    },
    report: key => readReport(key, reader(key)),
    async trace(key, row) {
      const text = await reader(key)(row.trace);
      if (!text) throw Error("缺少 Trace");
      return parseTrace(text, row);
    },
  };
}

export type EvidenceMatch = {
  run: string; report: string; row: CaseRow; line: number; exact: boolean; tool: string;
};

// 只比较经清单和场景校验的摘要，不上传本地证据。工具同名仅供回归参照。
export async function findEvidence(source: EvaluationSource, trace: string, tools: Set<string>, signal: AbortSignal) {
  const matches: EvidenceMatch[] = [];
  let skipped = 0;
  for (const header of await source.list()) {
    signal.throwIfAborted();
    let report: EvaluationRun;
    try { report = await source.report(header.key); }
    catch { skipped++; continue; }
    for (const row of report.rows) {
      if (!row.trace) continue;
      signal.throwIfAborted();
      try {
        const events = await source.trace(header.key, row);
        const exact = events.find(e => e.traceId === trace);
        const hit = exact ?? events.find(e => e.kind === "tool_result" && tools.has(e.label));
        if (hit) matches.push({run: header.key, report: header.id, row, line: hit.line, exact: !!exact, tool: hit.label});
      } catch { skipped++; }
    }
  }
  return { matches: matches.sort((a,b) => Number(b.exact)-Number(a.exact)), skipped };
}
