import { useEffect, useState } from "react";
import type { EvaluationRun } from "../lib/evaluation";
import "./runDiagnostics.css";

type Metric = number | null;
type Turns = {
  turns: number; completed: number; errors: number; cancelled: number; waiting: number;
  search_turns: number; card_turns: number; first_card_p95_ms: Metric; elapsed_p95_ms: Metric;
  known_tokens: number; tokens: Metric; known_costs: number; cost_usd: Metric;
  quote_turns: number; batches_p95: Metric; batches: number; sku_count: number; duplicates: number;
  quote_errors: number; tool_errors: number;
};
type Sample = { at: number; values: Record<string, Metric> };
type Report = {window: {capacity: number; all: Turns; direct: Turns; delegated: Turns}; history: Sample[]};

const groups = { all: "全部回合", direct: "直接执行", delegated: "含子代理" } as const;
const resources = {
  sessions: "会话（含已删）", deleted: "软删除标记", runs: "运行记录", events: "事件",
  evidence: "上下文证据", searches: "项目检索快照", pending: "未决交易请求",
  active: "执行中", agents: "缓存 Agent", claims: "会话声明", locks: "会话锁总数", held_locks: "持有中的锁",
  journal_bytes: "会话日志库", evidence_bytes: "证据库", feedback_bytes: "项目评测库", pending_bytes: "未决请求库",
};
const number = (n: Metric) => n == null ? "未知" : n.toLocaleString("zh-CN");
const seconds = (ms: Metric) => ms == null ? "未知" : (ms / 1000).toFixed(3) + " 秒";
const money = (n: number) => n === 0 ? "0" : String(Number(n.toPrecision(6)));
const time = (ms: number) => new Date(ms).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false });
function format(value: Metric, key: string) {
  if (value == null || !key.endsWith("_bytes")) return number(value);
  const unit = Math.abs(value) >= 1048576 ? 1048576 : Math.abs(value) >= 1024 ? 1024 : 1;
  return number(value / unit) + (unit === 1 ? " B" : unit === 1024 ? " KiB" : " MiB");
}

export function StrategySummary({ run }: {run: EvaluationRun}) {
  const [open, setOpen] = useState(false);
  if (!run.rows.length) return null;
  return <details className="diag-summary" onToggle={event=>setOpen(event.currentTarget.open)}>
    <summary>按策略查看任务成功率、耗时和实际消耗</summary>
    {open && <div className="ev-scroll"><table>
      <thead><tr><th>策略</th><th>成功率</th><th>场景 P95</th><th>实际 Token</th><th>已知用量 / 调用</th><th>每次成功成本</th></tr></thead>
      <tbody>{run.performance.map(row => <tr key={row.strategy}>
        <td>{row.strategy}</td>
        <td>{row.successRate == null ? "未知" : (row.successRate * 100).toFixed(1) + "%"}（{row.passed}/{row.runs}）</td>
        <td>{seconds(row.p95)}</td><td>{number(row.tokens)}</td><td>{row.known} / {row.calls}</td>
        <td>{row.costPerSuccess == null ? "未知" : money(row.costPerSuccess) + " " + row.currency}</td>
      </tr>)}</tbody>
    </table></div>}
    <p>成功按评测场景通过计算。每次成功成本包含失败与重试开销，需完整账本和已核实的计价来源。缺测保留未知。</p>
  </details>;
}

function Trend({ values }: {values: Metric[]}) {
  const known = values.filter((n): n is number => n != null);
  if (known.length < 2) return <small>待采样</small>;
  const lo = Math.min(...known), hi = Math.max(...known);
  const point = (n: number, i: number) => [2 + 116 * i / (values.length - 1), hi === lo ? 13 : 23 - (n-lo) * 20 / (hi-lo)];
  return <svg viewBox="0 0 120 26" aria-label="按采样顺序显示，缺测处断开" role="img">
    {values.map((n,i) => {
      if (n == null) return null;
      const [x,y] = point(n,i);
      const prev = values[i-1];
      const [x1,y1] = prev == null ? [x,y] : point(prev,i-1);
      return <g key={i}><line x1={x1} y1={y1} x2={x} y2={y} stroke="currentColor" strokeWidth={1.6}/>
        <rect x={x-1.5} y={y-1.5} width="3" height="3" fill="currentColor"><title>{number(n)}</title></rect></g>;
    })}
  </svg>;
}

function ResourceTable({ history }: {history: Sample[]}) {
  const first = history[0], last = history[history.length-1];
  return <section>
    <h2>会话与资源增长</h2>
    <p>{history.length} 次采样 · {time(first.at)} 至 {time(last.at)}（上海时间）</p>
    <div className="ev-scroll"><table>
      <thead><tr><th>资源</th><th>首次</th><th>当前</th><th>变化</th><th>采样趋势</th></tr></thead>
      <tbody>{Object.entries(resources).map(([key, label]) => {
        const a = first.values[key], b = last.values[key];
        const delta = history.length > 1 && a != null && b != null ? b-a : null;
        return <tr key={key}><td>{label}</td><td>{format(a,key)}</td><td>{format(b,key)}</td>
          <td>{delta == null ? "—" : (delta > 0 ? "+" : "") + format(delta,key)}</td>
          <td><Trend values={history.map(s=>s.values[key])}/></td></tr>;
      })}</tbody>
    </table></div>
    <p>保留本进程最近 60 次查看或刷新。文件大小包含 WAL，合并时可能下降。未初始化或读取失败显示未知。仅统计数量，不清理记录。</p>
  </section>;
}

export default function RunDiagnostics() {
  const [data,setData] = useState<Report>();
  const [group,setGroup] = useState<keyof typeof groups>("all");
  const [loading,setLoading] = useState(true);
  const [failed,setFailed] = useState(false);
  const [revision,setRevision] = useState(0);
  useEffect(() => {
    const ctrl = new AbortController();
    async function read() {
      try {
        const response = await fetch("/commerce/evaluation-quality/diagnostics", {
          signal: ctrl.signal, headers: {"X-Globex-Eval":"read"}, cache:"no-store", credentials:"omit",
        });
        if (!response.ok) throw Error();
        const report: Report = await response.json();
        if (!report.window?.all || !report.window.direct || !report.window.delegated ||
            !Array.isArray(report.history) || !report.history.length || !report.history.every(s => s?.values)) throw Error();
        if (!ctrl.signal.aborted) { setData(report); setFailed(false); }
      } catch { if (!ctrl.signal.aborted) setFailed(true); }
      finally { if (!ctrl.signal.aborted) setLoading(false); }
    }
    void read();
    return () => ctrl.abort();
  },[revision]);
  const row = data?.window[group];
  return <div className="run-diag">
    <header><strong>运行观测</strong><button disabled={loading} onClick={() => {setLoading(true);setRevision(n=>n+1);}}>
      {loading ? "正在读取…" : "刷新采样"}</button></header>
    {failed && <p role="alert">无法获取最新观测，请检查本机教学服务。{data && "当前保留上次结果。"}</p>}
    {data && row && <>
      <section>
        <nav aria-label="执行方式">{(Object.keys(groups) as (keyof typeof groups)[]).map(k =>
          <button key={k} aria-pressed={group===k} onClick={()=>setGroup(k)}>{groups[k]} · {number(data.window[k].turns)}</button>)}</nav>
        <p>当前教学进程最近 {number(data.window.capacity)} 个已结束的 AG-UI 回合。回合结束不代表任务通过或交易完成，任务成功率见评测报告。</p>
        {row.turns === 0 ? <p>暂无回合样本，完成一次选购后刷新采样。</p> : <>
          <dl>{[
            ["回合耗时 P95",seconds(row.elapsed_p95_ms),"完成 " + row.completed + " · 待审批 " + row.waiting + " · 失败 " + row.errors + " · 取消 " + row.cancelled],
            ["首张有效商品卡 P95",seconds(row.first_card_p95_ms),"有卡 " + row.card_turns + " / 检索 " + row.search_turns + " 回合"],
            ["实际 Token",number(row.tokens),"用量完整 " + row.known_tokens + " / " + row.turns + " 回合"],
            ["模型费用",row.cost_usd == null ? "未知" : money(row.cost_usd) + " USD","费用已知 " + row.known_costs + " / " + row.turns + " 回合"],
          ].map(([title, value, note])=><div key={title}><dt>{title}</dt><dd>{value}</dd><small>{note}</small></div>)}</dl>
          <h2>商品核价</h2>
          <dl>{[
            ["核价总批次", row.batches], ["每轮批次 P95", row.batches_p95], ["SKU 引用",row.sku_count],
            ["轮内重复引用",row.duplicates], ["报价请求失败",row.quote_errors], ["检索工具错误",row.tool_errors],
          ].map(([key,value])=><div key={key}><dt>{key}</dt><dd>{number(value as Metric)}</dd></div>)}</dl>
          <p>首卡从服务端开始执行计至本轮首次生成有价、有库存的默认规格卡。批次 P95 只看有核价的 {row.quote_turns} 个回合。报价失败与工具错误可能重叠。</p>
        </>}
      </section>
      <ResourceTable history={data.history}/>
    </>}
  </div>;
}
