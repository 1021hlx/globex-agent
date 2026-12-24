import { useEffect, useState } from "react";
import { validTrace } from "../lib/traceLinks";
import { TraceQuality, type Quality } from "./OnlineQuality";
import { findEvidence, teachingReports, type EvidenceMatch } from "../lib/evaluation";

type Locate = (match:EvidenceMatch, trace:string)=>void;

type Entry = {id:string; session:string; start:string; ms:number|null; error:boolean};
type Node = Entry & {kind:string; name:string; parent:string|null};
type Detail = Quality & {url:string; nodes:Node[]; audit:{
  trace_id:string; issues:string[]; component_counts:Record<string, number>;
  input_tokens:number|null; output_tokens:number|null; cost_usd:number|null;
}};
const dayNow = () => new Date(Date.now()+8*3600000).toISOString().slice(0,10);
const time = (s:string) => s.slice(11,19);
const duration = (ms:number|null) => ms===null ? "未结束" : ms<1000 ? ms+" ms" : (ms/1000).toFixed(2)+" s";
const kinds:Record<string,string> = {TOOL:"工具", AGENT:"智能体", GENERATION:"模型", SPAN:"步骤"};
const problems:Record<string,string> = {
  required_components_missing:"缺少对话入口、智能体或模型节点", parent_observations_missing:"缺少父节点",
  observations_unfinished:"节点尚未结束", observations_contain_errors:"有节点报错",
  model_usage_incomplete:"Token 记录不完整", single_root_missing:"根节点数量异常",
  observation_parent_cycle:"父子关系循环", agent_api_ancestor_missing:"智能体未关联请求",
  model_agent_ancestor_missing:"模型未关联智能体", tool_agent_ancestor_missing:"工具未关联智能体",
};

function useCloud<T>(query:string, revision:number) {
  const [result,setResult] = useState<{key:string; data?:T; error?:string}>();
  const key = query + "/" + revision;
  useEffect(() => {
    if (!query) return;
    const controller = new AbortController();
    const {signal} = controller;
    const sync = query.startsWith("trace_id=");
    void fetch("/commerce/evaluation-traces?"+query, {signal, cache:"no-store", credentials:"omit",
      method:sync?"POST":"GET",headers:{"X-Globex-Eval":sync?"review":"read"}}).then(async response => {
      const json = await response.json();
      if (signal.aborted) return;
      if (response.ok) setResult({key,data:json});
      else setResult({key,error: typeof json.detail==="string" ? json.detail : "无法读取在线记录。"});
    }).catch(() => { if(!signal.aborted) setResult({key,error:"无法连接教学服务，请检查后端状态。"}); });
    return () => controller.abort();
  },[query,key]);
  return result?.key===key ? result : undefined;
}

export default function OnlineTraces({initialTrace,locate,openCases}:{initialTrace:string; locate?:Locate;openCases?:()=>void}) {
  const [day,setDay] = useState(dayNow);
  const [selected,select] = useState(initialTrace);
  const [filter,setFilter] = useState(initialTrace);
  const [revision,refresh] = useState(0);
  const query = filter.trim().toLowerCase();
  const direct = validTrace(query);
  const list = useCloud<{rows:Entry[]}>(direct || !day ? "" : "day="+day,revision);
  const rows = list?.data?.rows.filter(r=>r.id.includes(query)||r.session.includes(query)) ?? [];
  const current = direct ? query : (rows.find(r=>r.id===selected)??rows[0])?.id;
  const detail = useCloud<Detail>(current ? "trace_id="+current : "",revision);
  return <div className="ev-online">
    <div className="ev-toolbar">
      <label>北京时间 <input aria-label="对话日期" type="date" value={day} max={dayNow()} onChange={e=>{
        setDay(e.target.value); setFilter(""); select("");
      }}/></label>
      <input type="search" aria-label="查找对话" placeholder="搜索会话或 Trace ID，完整 ID 可跨日定位" value={filter} onChange={e=>setFilter(e.target.value)}/>
      {filter && <button onClick={()=>setFilter("")}>返回当日</button>}
      <button onClick={()=>refresh(n=>n+1)}>刷新</button>
    </div>
    <p className="ev-caption">Langfuse 只读 · 不读取问答正文 · 查看时将评分异常加入本地待审核列表 · 链路检查仅验证调用记录</p>
    <div className="ev-online-grid">
      {!direct && <aside className="ev-card">
        <div className="ev-heading"><strong>对话请求</strong><span className="ev-tag">{list?.data ? rows.length+" 轮" : "—"}</span></div>
        {!day ? <p>请选择日期。</p> : list?.error ? <p role="alert">{list.error}</p> : !list ? <p>正在查询 Langfuse…</p> :
          !rows.length ? <p>没有匹配的对话。</p> : <div className="ev-turns">
            {rows.map(row=><button key={row.id} aria-pressed={current===row.id} onClick={()=>select(row.id)}>
              <b>{time(row.start)}</b><span className={row.error?"ev-bad":""}>{row.error?"请求错误":duration(row.ms)}</span>
              <small>会话 {row.session.slice(0,8)||"未知"} · {row.id.slice(0,8)}</small>
            </button>)}
          </div>}
      </aside>}
      {current && <section className="ev-card" style={direct?{gridColumn:"1/-1"}:undefined}>
        {detail?.error ? <p className="ev-warning" role="alert">{detail.error}</p> : !detail?.data ? <p>正在核对节点和父子关系…</p> :
          <TraceDetail key={current} detail={detail.data} locate={locate} openCases={openCases} />}
      </section>}
    </div>
  </div>;
}

function TraceDetail({detail,locate,openCases}:{detail:Detail;locate?:Locate;openCases?:()=>void}) {
  const {nodes,audit,url}=detail;
  const [filter,setFilter]=useState("");
  const [focused,setFocused]=useState("");
  const counts=audit.component_counts;
  const start=Date.parse(nodes[0].start);
  const byId=new Map(nodes.map(n=>[n.id,n]));
  function depth(node:Node) {
    let parent=node.parent, level=0;
    while(parent && byId.has(parent) && level<6) { level++; parent=byId.get(parent)!.parent; }
    return level;
  }
  const visible=nodes.filter(n=>focused?n.id===focused:(kinds[n.kind]+" "+n.name).toLowerCase().includes(filter.trim().toLowerCase()));
  return <>
    <div className="ev-heading"><strong>{nodes[0].start.slice(0,19).replace("T"," ")}</strong>
      <span className={"ev-tag "+(audit.issues.length?"ev-bad":"ev-good")}>{audit.issues.length?"需核对":"链路完整"}</span>
      <a href={url} target="_blank" rel="noreferrer">在 Langfuse 打开 ↗</a>
    </div>
    <p><code>{audit.trace_id}</code></p>
    {audit.issues.length>0 && <p className="ev-warning">{audit.issues.map(i=>problems[i]||i).join(" · ")}</p>}
    <div className="ev-stages">{[["智能体",counts.agent],["模型调用",counts.model],["工具调用",counts.tool],["节点总数",nodes.length]].map(([k,v])=>
      <div key={k}>{k}<strong>{v??0}</strong></div>)}</div>
    <p>输入 {audit.input_tokens??"未知"} / 输出 {audit.output_tokens??"未知"} Tokens · 费用 {audit.cost_usd===null?"未知":"$"+audit.cost_usd}</p>
    <TraceQuality detail={detail} traceId={audit.trace_id} openCases={openCases} locateSpan={id=>{
      setFocused(id);setFilter("");
      requestAnimationFrame(()=>document.getElementById("ev-selected-span")?.scrollIntoView?.({block:"center"}));
    }} spans={new Set(byId.keys())}/>
    {locate && <RelatedEvidence detail={detail} locate={locate}/>}
    {focused && <p id="ev-selected-span">定位节点 <code>{focused}</code>　<button onClick={()=>setFocused("")}>显示完整调用链</button></p>}
    <input type="search" aria-label="筛选调用节点" placeholder="筛选工具、模型或节点名" value={filter} onChange={e=>{setFocused("");setFilter(e.target.value);}}/>
    <div className="ev-chain">{visible.map(n=><div key={n.id} style={{paddingLeft:depth(n)*12}}>
      <span className={"ev-tag "+(n.error?"ev-bad":n.kind==="TOOL"?"ev-good":"")}>{kinds[n.kind]}</span>
      <div>{n.name}{n.error && " · 错误"}<br/><small>+{Date.parse(n.start)-start} ms{n.parent && " · 上级 "+(byId.get(n.parent)?.name??"缺失")}</small></div>
      <code>{duration(n.ms)}</code>
    </div>)}</div>
    {!visible.length && <p>未匹配到节点。</p>}
  </>;
}

function RelatedEvidence({detail,locate}:{detail:Detail;locate:Locate}) {
  const [open,setOpen]=useState(false);
  const [result,setResult]=useState<Awaited<ReturnType<typeof findEvidence>>>();
  const [failed,setFailed]=useState(false);
  const trace=detail.audit.trace_id;
  useEffect(()=>{
    if(!open) return;
    const controller=new AbortController();
    const tools=new Set(detail.nodes.filter(n=>n.kind==="TOOL").map(n=>n.name.replace(/^execute_tool /,"")));
    setFailed(false);
    setResult(undefined);
    void findEvidence(teachingReports,trace,tools,controller.signal)
      .then(data=>{ if(!controller.signal.aborted) setResult(data); })
      .catch(()=>{ if(!controller.signal.aborted) setFailed(true); });
    return ()=>controller.abort();
  },[open,detail,trace]);
  return <div className="ev-related">
    <button aria-expanded={open} onClick={()=>setOpen(!open)}>{open?"收起本地证据":"查找本地评测证据"}</button>
    {open && (failed ? <p>无法读取项目报告。</p> : !result ? <p>正在核对本地事件…</p> : <>
      <p>同一 Trace {result.matches.filter(m=>m.exact).length} 项 · 同工具仅供回归参考
        {result.skipped>0 && " · 无法读取 "+result.skipped+" 项"}</p>
      {!result.matches.length && <small>未找到相同 ID 或相同工具的记录。</small>}
      <div>{result.matches.map(m=><button key={m.run+m.row.key} onClick={()=>locate(m,trace)}>
        <b>{m.exact?"ID 一致":"同工具 · "+m.tool}</b>　{m.row.id} · {m.row.strategy} · #{m.line}
        <small>{m.report}</small>
      </button>)}</div>
    </>)}
  </div>;
}
