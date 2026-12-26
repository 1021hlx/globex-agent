import { useEffect, useRef, useState } from "react";
import { folderReports, teachingReports, type CaseRow, type EvaluationRun, type EvaluationSource, type RunHeader } from "../lib/evaluation";
import Icon from "./Icon";
import OnlineTraces from "./OnlineTraces";
import { QualityDashboard } from "./OnlineQuality";
import RunDiagnostics, { StrategySummary } from "./RunDiagnostics";
import type { EvidenceMatch } from "../lib/evaluation";
import "./evaluationWorkspace.css";

const statusNames: Record<string, string> = { completed: "已完成", failed: "运行失败", running: "运行中", cancelled: "已取消" };
const profiles: Record<string, string> = { smoke: "冒烟评测", cross_version: "跨版本对比", dev: "开发集", release: "留出集", diagnostic: "诊断", contracts: "安全契约" };
const eventNames: Record<string, string> = { model_request: "模型请求", model_response_contract: "响应协议", tool_result: "工具结果", lookup_result: "事实回查" };
const duration = (ms: number | null) => ms === null ? "未知" : (ms / 1000).toFixed(3) + " s";
const outcome = (passed: boolean | null) => passed === null ? "未知" : passed ? "通过" : "失败";
const tone = (passed: boolean | null) => passed === null ? "" : passed ? "ev-good" : "ev-bad";
const label = (run: RunHeader) => profiles[run.profile] ?? run.profile;
const defaultSource = import.meta.env.MODE === "development" ? teachingReports : null;
type Tab = "运行概览" | "历史对比" | "Trace 定位";

export default function EvaluationWorkspace({ initialSource = defaultSource, initialTrace = "" }: { initialSource?: EvaluationSource | null; initialTrace?: string }) {
  const [online, setOnline] = useState<string | null>(initialTrace || null);
  const quality = online === "searches" || online === "cases" ? online : null;
  const [evidence, setEvidence] = useState<EvidenceMatch>();
  function locate(match: EvidenceMatch, trace: string) {
    change(teachingReports, match.run);
    setEvidence(match);
    setReturnTrace(trace);
    setOnline(null);
  }
  const [returnTrace, setReturnTrace] = useState("");
  const [source, setSource] = useState(initialSource);
  const [headers, setHeaders] = useState<RunHeader[]>([]);
  const [selected, setSelected] = useState("");
  const visibleKey = useRef("");
  const [run, setRun] = useState<EvaluationRun | null>(null);
  const [revision, setRevision] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(!!source);
  const picker = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!source || online !== null) return;
    let active = true;
    let timer: number | undefined;
    async function update(store: EvaluationSource) {
      try {
        const items = await store.list();
        if (!active) return;
        setHeaders(items);
        const next = items.find(h => h.key === (selected || visibleKey.current)) ?? items[0];
        if (evidence && next?.key !== evidence.run) throw Error("证据目录不可用");
        const detail = next ? await store.report(next.key) : null;
        if (!active) return;
        visibleKey.current = detail?.key ?? "";
        setRun(detail);
        setError("");
      } catch {
        if (active) setError("暂时无法读取报告。请检查目录、文件格式和大小，单个文件上限为 64 MB。");
      } finally {
        if (active) {
          setBusy(false);
          if (store === teachingReports) timer = window.setTimeout(() => update(store), 10000);
        }
      }
    }
    void update(source);
    return () => { active = false; window.clearTimeout(timer); };
  }, [source, selected, revision, online, evidence]);

  function change(next: EvaluationSource, key = "") {
    setEvidence(undefined); setReturnTrace("");
    setBusy(true); setError(""); setRun(null); setSelected(key);
    if (source !== next) { setHeaders([]); visibleKey.current = ""; }
    setSource(next); setRevision(n => n + 1);
  }

  return <section className="eval-workspace" aria-label="评测中心">
    {import.meta.env.DEV && <div className="ev-modes">
      <button aria-pressed={online === null} onClick={() => setOnline(null)}>评测报告</button>
      <button aria-pressed={online !== null && !quality && online !== "diagnostics"} onClick={() => setOnline("")}>在线对话 · Langfuse</button>
      <button className="diag-mode" aria-pressed={online === "diagnostics"} onClick={() => setOnline("diagnostics")}>运行观测</button>
      <button aria-pressed={online === "searches"} onClick={() => setOnline("searches")}>检索分析</button>
      <button aria-pressed={online === "cases"} onClick={() => setOnline("cases")}>Bad Case 库</button>
    </div>}
    {online === "diagnostics" ? <RunDiagnostics/> : quality ? <QualityDashboard key={quality} mode={quality} openTrace={setOnline}/> :
      online !== null && <OnlineTraces key={online} initialTrace={online} locate={locate} openCases={()=>setOnline("cases")} />}
    <div hidden={online !== null}>
    {returnTrace && <p><button onClick={()=>setOnline(returnTrace)}>← 返回在线对话</button>　{evidence?.exact ? "Trace ID 一致" : "同工具回归参考 · 与线上对话分开评估"}</p>}
    <div className="ev-toolbar">
      <select aria-label="评测运行" value={run?.key || selected} disabled={!headers.length}
        onChange={e => source && change(source, e.target.value)}>
        {!headers.length && <option value="">{busy ? "正在查找报告…" : "暂无运行记录"}</option>}
        {headers.map(h => <option key={h.key} value={h.key}>{label(h)} · {statusNames[h.status] ?? h.status} · {h.id}</option>)}
      </select>
      {source === teachingReports && <button disabled={busy} onClick={() => { setBusy(true); setRevision(n => n + 1); }}><Icon name="refresh" />刷新</button>}
      {source !== teachingReports && initialSource && <button onClick={() => change(initialSource)}>返回项目报告</button>}
      <button onClick={() => picker.current?.click()}>选择报告目录</button>
      <input type="file" hidden multiple ref={picker} {...{ webkitdirectory: "" }} onChange={e => {
        const files = Array.from(e.target.files ?? []);
        if (files.length) change(folderReports(files));
        e.target.value = "";
      }} />
    </div>
    <div className="ev-caption">Harness · {source === teachingReports ? "项目报告 · 每 10 秒刷新" : "本地文件 · 仅在浏览器读取"} · {headers.length} 份报告</div>
    {error && <p className="ev-warning" role="alert">{error}{run && " 当前保留上次读取的结果。"}</p>}
    {!run && !error && <div className="ev-card ev-empty" role="status">{busy ? "正在读取评测记录…" : "请选择包含 manifest.json 和 results.json 的 Harness 报告目录，可同时读取多个子目录。"}</div>}
    {run && source && <RunDetail key={run.key} run={run} source={source} revision={revision} inspect={setOnline} evidence={evidence} />}
    </div>
  </section>;
}

function RunDetail({ run, source, revision, inspect, evidence }: { run: EvaluationRun; source: EvaluationSource; revision: number; inspect: (id:string)=>void; evidence?: EvidenceMatch }) {
  const [tab, setTab] = useState<Tab>(evidence ? "Trace 定位" : "运行概览");
  const [query, setQuery] = useState("");
  const [failedOnly, setFailedOnly] = useState(false);
  const [target, setTarget] = useState(evidence?.row.key ?? "");
  const [page, setPage] = useState(0);
  const { rows, contracts, strategies } = run;
  const failed = rows.filter(r => r.passed === false);
  const filtered = rows.filter(r => (!failedOnly || r.passed === false) &&
    [r.id, r.strategy, r.layer, r.error, r.trace, ...r.checks.map(c => c.label)].join(" ").toLowerCase().includes(query.trim().toLowerCase()));
  const sorted = [...filtered].sort((a, b) => Number(b.passed === false) - Number(a.passed === false) || (b.ms ?? -1) - (a.ms ?? -1));
  const current = rows.find(r => r.key === target) ?? sorted[0];
  const passed = rows.filter(r => r.passed === true).length;
  const cross = run.profile === "cross_version";
  const gate = run.gates.length ? run.gates.every(g => g.status === "BENEFIT_VERIFIED") ? "收益已验证"
    : run.gates.some(g => g.status === "BLOCKED") ? "未达标" : "未知" : "未评估";
  const noData = !rows.length;
  const stage = run.status !== "completed" || !run.complete ? "未完成" : gate;
  function openTrace(row: CaseRow) {
    setTarget(row.key); setTab("Trace 定位");
  }
  const summary = [
    ["安全契约", contracts.total ? (contracts.ok ?? "未知") + " / " + contracts.total : "未执行", contracts.passed],
    ["场景执行", rows.length + " / " + run.expected, run.complete ? true : null],
    ["场景通过", passed + " / " + rows.length, failed.length ? false : noData || passed !== rows.length ? null : true],
    ["收益门禁", stage, stage === "收益已验证" ? true : null],
  ] as const;
  const right = strategies.filter(s => s !== "current");
  const [peer, setPeer] = useState(right[0]);
  const groups = new Map<string, Map<string, CaseRow>>();
  for (const row of rows) {
    if (row.strategy !== "current" && row.strategy !== peer) continue;
    const key = row.id + "/" + row.repetition;
    if (!groups.has(key)) groups.set(key, new Map());
    groups.get(key)!.set(row.strategy, row);
  }
  const matches = new Set(filtered.map(r => r.key));
  const pairs = [...groups.values()].filter(g => [...g.values()].some(r => matches.has(r.key)));
  const limit = 20;
  const total = tab === "历史对比" ? pairs.length : sorted.length;
  const last = Math.max(0, Math.ceil(total / limit) - 1);
  const offset = Math.min(last, page) * limit;
  const max = rows.reduce((n, r) => Math.max(n, r.ms ?? 0), 1);

  return <>
    <div className="ev-card">
      <div className="ev-heading"><strong>{label(run)}</strong><span className={"ev-tag " + (run.status === "failed" ? "ev-bad" : run.status === "completed" ? "ev-good" : "")}>{statusNames[run.status] ?? run.status}</span>
        <span>{run.model || "模型未知"}</span><code>源码 {run.sources.join(" → ") || "未知"}</code>
      </div>
      <div className="ev-stages">{summary.map(([name, value, state], i) => <div key={name}>
        <span>0{i + 1}　{name}</span><strong className={tone(state)}>{value}</strong>
      </div>)}</div>
      <StrategySummary run={run}/>
      {run.active && <p>正在执行 {run.active.id} · {run.active.strategy} · 第 {run.active.repetition + 1} 次</p>}
      {run.error && <p className="ev-warning">{run.error === "contract_checks_failed" ? "安全契约未通过，请查看 contracts.xml 和 contracts.log。" : run.error}
        {!!contracts.skipped && " 跳过 " + contracts.skipped + " 项。"}</p>}
      {run.gates.map(g => <details key={g.strategy} className="ev-gate">
        <summary>{g.strategy} · {g.status}　{g.reasons[0] || "查看门禁说明"}</summary>
        <ul>{g.reasons.map(reason => <li key={reason}>{reason}</li>)}</ul>
        <small>以原始 summary.json 为准，评测结果不会自动发布。</small>
      </details>)}
    </div>
    {!noData ? <div className="ev-card">
      <div className="ev-tabs">{(["运行概览", "历史对比", "Trace 定位"] as const).map(t =>
        <button key={t} aria-pressed={tab === t} onClick={() => { setTab(t); setPage(0); }}>{t}</button>)}</div>
      {tab === "Trace 定位" ? <>
        <select aria-label="定位场景" value={current?.key ?? ""} onChange={e => setTarget(e.target.value)}>
          {!current && <option value="">选择场景</option>}
          {rows.map(r => <option key={r.key} value={r.key}>{r.id} · {r.strategy} · 第 {r.repetition + 1} 次 · {outcome(r.passed)}</option>)}
        </select>
        {current && <TracePanel key={current.key + revision} source={source} runKey={run.key} row={current} inspect={inspect}
          initialLine={evidence?.row.key === current.key ? evidence.line : 0} />}
      </> : <>
        <div className="ev-toolbar">
          <input type="search" placeholder="搜索场景、策略、断言或 Trace 文件" aria-label="搜索场景" value={query} onChange={e => { setQuery(e.target.value); setPage(0); }} />
          <label><input type="checkbox" checked={failedOnly} onChange={e => { setFailedOnly(e.target.checked); setPage(0); }} /> 仅失败 ({failed.length})</label>
        </div>
        {tab === "历史对比" && <p>{cross ? "跨版本对比 · 两侧按原策略配对" : "当前运行内的策略对比。跨版本请在顶部选择「跨版本对比」报告。"}
          {right.length > 1 && <select aria-label="候选策略" value={peer} onChange={e => setPeer(e.target.value)}>{right.map(s => <option key={s}>{s}</option>)}</select>}</p>}
        {!total ? <p className="ev-empty">没有符合条件的场景。</p> : <div className="ev-scroll"><table className={tab === "历史对比" ? "ev-pairs" : "ev-rows"}>
          {tab === "历史对比" ? <>
            <thead><tr><th>场景 / 重复</th><th>{cross ? "基线" : "current"}</th><th>{cross ? "候选" : peer}</th><th>耗时变化</th></tr></thead>
            <tbody>{pairs.slice(offset, offset + limit).map(group => {
              const a = group.get("current"), b = group.get(peer), first = a ?? b!;
              const diff = a?.ms != null && b?.ms != null ? Math.round(b.ms - a.ms) : null;
              return <tr key={first.key}><td>{first.id} · {first.repetition + 1}</td>
                {[a, b].map((r, i) => <td key={i} data-label={cross ? (i ? "候选" : "基线") : (i ? peer : "current")}>{r ? <button className="ev-link" onClick={() => openTrace(r)}>{duration(r.ms)} · {outcome(r.passed)}</button> : "缺失"}</td>)}
                <td>{diff === null ? "未知" : (diff > 0 ? "+" : "") + diff + " ms"}</td></tr>;
            })}</tbody>
          </> : <>
            <thead><tr><th>场景 / 重复</th><th>策略</th><th>结果</th><th>模型请求</th><th>耗时</th><th>证据</th></tr></thead>
            <tbody>{sorted.slice(offset, offset + limit).map(r => <tr key={r.key}>
              <td>{r.id} · {r.repetition + 1}</td><td>{r.strategy}</td><td className={tone(r.passed)}>{outcome(r.passed)}</td>
              <td>{r.usage.length || "—"}</td><td><span className="ev-bar"><i style={{ width: ((r.ms ?? 0) / max * 100) + "%" }} /></span>{duration(r.ms)}</td>
              <td><button className="ev-link" onClick={() => openTrace(r)}>查看 Trace →</button></td>
            </tr>)}</tbody>
          </>}
        </table></div>}
        {last > 0 && <div className="ev-pages"><button disabled={!offset} onClick={() => setPage(offset / limit - 1)}>上一页</button>
          {offset / limit + 1} / {last + 1}<button disabled={offset / limit === last} onClick={() => setPage(offset / limit + 1)}>下一页</button></div>}
      </>}
    </div> : <div className="ev-card ev-empty">尚无场景结果，无法定位模型调用。</div>}
  </>;
}

function TracePanel({ source, runKey, row, inspect, initialLine }: { source: EvaluationSource; runKey: string; row: CaseRow; inspect: (id:string)=>void; initialLine:number }) {
  const [events, setEvents] = useState<Awaited<ReturnType<EvaluationSource["trace"]>>>([]);
  const [error, setError] = useState(false);
  const [index, setIndex] = useState(initialLine);
  const [filter, setFilter] = useState("");
  useEffect(() => {
    let active = true;
    if (row.trace) void source.trace(runKey, row).then(data => {
      if (active) setEvents(data);
    }).catch(() => { if (active) setError(true); });
    return () => { active = false; };
  }, [source, runKey, row.trace, row.key]);
  const visible = events.filter(e => [e.kind, eventNames[e.kind], e.label, e.status, "#" + e.line].join(" ").toLowerCase().includes(filter.trim().toLowerCase()));
  const selected = visible.find(e => e.line === index) ?? visible[0];
  return <>
    <p>{row.layer} · 原策略 {row.original || "未知"} · {duration(row.ms)} · <b className={tone(row.passed)}>{outcome(row.passed)}</b> {row.error}</p>
    <div className="ev-trace">
      <div>
        <h2>Trace 事件</h2>
        {error || !row.trace ? <p className="ev-warning">Trace 缺失或与场景不匹配，请核对原报告。</p> :
        !events.length ? <p>正在读取事件…</p> : <>
          <input type="search" aria-label="筛选事件" placeholder="搜索工具名、事件或 #行号" value={filter} onChange={e => setFilter(e.target.value)} />
          <div className="ev-events">{visible.map(e => <button key={e.line} aria-pressed={selected?.line === e.line} onClick={() => setIndex(e.line)}>
            <span>#{e.line}</span><span>{eventNames[e.kind] ?? e.kind} <small>{e.label} {e.status}</small></span><code>+{e.ms} ms</code>
          </button>)}</div>
          {!selected && <p>未匹配到事件。</p>}
        </>}
      </div>
      <div>
        <h2>证据位置</h2>
        <code>{row.trace || "未知"}{selected && ":" + selected.line}</code>
        {selected && <p>{selected.kind} · {selected.label} {selected.status}</p>}
        <small>时间相对首条事件。{!selected?.traceId && "此事件未记录在线 Trace ID。"}</small>
        {selected?.traceId && <p><code>{selected.traceId}</code>
          {source === teachingReports && <button onClick={() => inspect(selected.traceId!)}>核对在线链路 ↗</button>}
        </p>}
        <h2>场景断言</h2>
        {!row.checks.length && <small>没有断言记录</small>}
        {row.checks.map(c => <div key={c.label} className={tone(c.passed)}>{outcome(c.passed)}　{c.label}</div>)}
        <h2>模型请求 · {row.usage.length} 条记录</h2>
        {row.usage.map((u, i) => <p key={i}>#{i + 1} {u.kind} · {duration(u.ms)}<br />输入 {u.input ?? "未知"} / 输出 {u.output ?? "未知"} tokens</p>)}
      </div>
    </div>
  </>;
}
