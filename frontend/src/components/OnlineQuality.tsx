import { useEffect, useState } from "react";

type Scores = Record<string, number[]>;
type Row = {
  product:string; before:number; score:number; vector:number|null; bm25:number|null;
  after:number|null; rerank:number|null; final:number|null; outcome:string;
};
type Evidence = {trace_id:string; time:string; signals:string[]; scores?:Scores; dropped?:string[]; strategy?:string; top_k?:number;rank_changes?:Row[]};
type Search = Evidence & {
  id:string; span:string; state:string; strategy:string; candidates:number; hits:number;
  rows:Row[]; filtered:Pick<Row,"product"|"outcome">[];
};
type Candidate = {id:string; evidence:Evidence; status:string; reviewer:string; note:string; exported:boolean};
export type Quality = {
  scores?:Scores; score_error?:boolean; score_signals?:string[]; local_error?:boolean;
  searches?:Search[]; cases?:{id:string; status:string}[];
};
const reasons:Record<string,string> = {
  manual:"人工标记 · 待核对任务表现",
  vector_failed:"向量召回降级", rerank_failed:"重排失败，已回退", empty:"未返回商品", rank_exit:"重排后跌出 Top-K",
  p0_failed:"P0 未通过", task_failed:"任务未通过", low_eval:"综合评分低于 0.7",
  outside:"未进 Top-K", duplicate:"已去重", filtered:"已过滤", over_price_cap:"超预算", category_mismatch:"品类不符",
  material_excluded:"材质被排除", material_required_missing:"缺少指定材质", ship_to_unavailable:"无法配送",
  offer_unavailable:"暂无报价", out_of_stock:"缺货", requested_sku_out_of_stock:"规格缺货",
};
const states:Record<string,string> = {applied:"已重排",disabled:"重排未启用",failed:"重排降级",na:"无需重排"};
const statuses:Record<string,string> = {unreviewed:"待审核", accepted:"已确认", rejected:"已忽略"};
const names:Record<string,string> = {"eval.score":"综合评分","eval.p0_pass":"P0","eval.task_success":"任务结果"};
const api = "/commerce/evaluation-quality/";
const label = (signals:string[])=>signals.map(s=>reasons[s]??s).join(" · ");
const dateNow = ()=>new Date(Date.now()+8*3600000).toISOString().slice(0,10);
const number = (v:number|null)=>v===null?"—":String(Number(v.toFixed(6)));
const display = (key:string, scores?:Scores)=>scores?.[key]?.map(n=>key==="eval.score"?number(n):n?"通过":"未通过").join(" / ") || "未评测";

function ScoreStrip({scores}:{scores:Scores}) {
  return <div className="ev-score-strip">{Object.keys(names).map(k=><div key={k}>
    {names[k]}<b>{display(k,scores)}</b>
  </div>)}</div>;
}

export function TraceQuality({detail,openCases,locateSpan,spans,traceId}:{
  detail:Quality;openCases?:()=>void;locateSpan:(id:string)=>void;spans:Set<string>;traceId?:string
}) {
  const [marked,setMarked]=useState<Quality["cases"]>();
  const [saving,setSaving]=useState(false);
  const [failed,setFailed]=useState(false);
  const cases=marked??detail.cases;
  const pending = cases?.filter(c=>c.status==="unreviewed").length??0;
  async function mark(){
    setSaving(true);setFailed(false);
    try {
      const res=await fetch("/commerce/evaluation-traces?trace_id="+traceId+"&manual=true",
        {method:"POST",headers:{"X-Globex-Eval":"review"},credentials:"omit",cache:"no-store"});
      const data=await res.json();
      if(!res.ok||!data.cases?.length) setFailed(true);
      else setMarked(data.cases);
    } catch {setFailed(true);}
    finally {setSaving(false);}
  }
  return <div className="ev-quality">
    <div className="ev-heading"><strong>任务质量</strong><small>Langfuse Score</small>
      {!!cases?.length && <button className="ev-link" onClick={openCases}>Bad Case 库 · {pending} 待审核 ↗</button>}
      {traceId && !cases?.length && !detail.local_error && <button className="ev-link" disabled={saving} onClick={mark}>{saving?"正在核对…":"标为待审核"}</button>}
    </div>
    {failed && <p role="alert">标记失败，请刷新后重试。</p>}
    {detail.score_error?<p className="ev-warning">评分服务暂不可用，调用链仍可查看。</p> :
      detail.scores && Object.keys(detail.scores).length?<ScoreStrip scores={detail.scores}/>:
      <p className="ev-caption">未评测 · 这条 Trace 暂无可关联的任务评分。</p>}
    {!!detail.score_signals?.length && <p className="ev-warning">{label(detail.score_signals)}</p>}
    {detail.local_error?<p role="alert">本地检索证据和审核库暂不可用。</p>:
      detail.searches?.length?detail.searches.map((s,i)=><Ranking key={s.id} item={s} index={i}
        locate={spans.has(s.span)?()=>locateSpan(s.span):undefined}/>):
      <small>无检索或重排证据 · 仅新商品搜索记录排名</small>}
  </div>;
}

function Ranking({item:s, index, locate, expanded=false}:{item:Search;index:number;locate?:()=>void; expanded?:boolean}) {
  const [sortAfter,setSortAfter]=useState(true);
  const applied=s.state==="applied";
  const hybrid=s.strategy.startsWith("hybrid")||s.strategy.startsWith("bm25");
  const rows=sortAfter && applied?[...s.rows].sort((a,b)=>a.after!-b.after!):s.rows;
  return <details className="ev-ranking" open={expanded}>
    <summary>检索 {index+1} · {s.strategy}　<span className={"ev-tag "+(s.state==="failed"?"ev-bad":applied?"ev-good":"")}>{states[s.state]}</span>　返回 {s.hits} 件</summary>
    <p className="ev-caption">候选 {s.candidates} 件 · Top {s.top_k} · 节点 <code>{s.span}</code> {locate && <button className="ev-link" onClick={locate}>定位调用</button>}</p>
    {!!s.signals.length && <p className="ev-warning">{label(s.signals)} {s.dropped?.join("、")} · 需结合需求复核</p>}
    {applied && <button onClick={()=>setSortAfter(!sortAfter)}>按{sortAfter?"召回":"重排"}顺序查看</button>}
    {!!rows.length && <div className="ev-rank-table"><table><thead><tr>
      <th>商品</th>{hybrid && <><th>向量分</th><th>BM25</th></>}<th>{hybrid?"融合分 RRF":"召回分"}</th>
      <th>召回名次</th>{applied && <><th>重排分</th><th>重排名次</th><th>变化</th></>}<th>最终结果</th>
    </tr></thead><tbody>{rows.map(r=>{
      const delta=r.after===null?0:r.before-r.after;
      return <tr key={r.before}><td>{r.product}</td>{hybrid && <><td>{number(r.vector)}</td><td>{number(r.bm25)}</td></>}
        <td>{number(r.score)}</td><td>{r.before}</td>{applied && <><td>{number(r.rerank)}</td><td>{r.after}</td>
        <td className={delta>0?"ev-good":delta<0?"ev-bad":""}>{delta>0?"↑ "+delta:delta<0?"↓ "+(-delta):"—"}</td></>}
        <td>{r.final?<span className="ev-tag ev-good">返回 #{r.final}</span>:reasons[r.outcome]||r.outcome}</td></tr>;
    })}</tbody></table></div>}
    {s.rows.length<s.candidates && <small>已展示 {s.rows.length} 条候选摘要。</small>}
    {!!s.filtered.length && <p className="ev-caption">过滤样例　{s.filtered.map(r=>r.product+" · "+(reasons[r.outcome]||r.outcome)).join("　")}</p>}
  </details>;
}

async function request(path:string, signal?:AbortSignal, body?:object) {
  const response=await fetch(api+path,{signal,credentials:"omit",cache:"no-store",method:body?"POST":"GET",
    headers:body?{"X-Globex-Eval":"review","Content-Type":"application/json"}:{"X-Globex-Eval":"read"},
    body:body?JSON.stringify(body):undefined});
  const data=await response.json();
  if(!response.ok) throw Error(typeof data.detail==="string"?data.detail:"操作失败，请核对内容并刷新。");
  return data;
}

function Decision({item,refresh}:{item:Candidate;refresh:()=>void}) {
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [exported,setExported]=useState(item.exported);
  async function submit(body?:object) {
    setBusy(true);setError("");
    try {
      if(body) {
        await request("review",undefined,body);
        refresh();
      } else {
        const {proposal}=await request("proposal?id="+item.id,undefined,{});
        const url=URL.createObjectURL(new Blob([JSON.stringify(proposal,null,2)],{type:"application/json"}));
        const link=document.createElement("a");
        link.href=url;link.download="proposal-"+item.id.slice(0,12)+".json";link.click();
        setTimeout(()=>URL.revokeObjectURL(url),1000);
        setExported(true);
      }
    } catch(e){setError(e instanceof Error?e.message:"操作失败");}
    finally {setBusy(false);}
  }
  return <>
    {item.status==="unreviewed"?<form className="ev-review" onSubmit={e=>{
      e.preventDefault();
      const values=new FormData(e.currentTarget);
      void submit({id:item.id,decision:values.get("decision"),reviewer:values.get("reviewer"),note:values.get("note")});
    }}>
      <input name="reviewer" required maxLength={40} placeholder="审核人" aria-label="审核人"/>
      <input name="note" required maxLength={240} placeholder="审核理由，请勿填写买家原文或凭据" aria-label="审核理由"/>
      <select required defaultValue="" name="decision" aria-label="审核结论"><option value="" disabled>选择结论</option>
        <option value="accept">确认 Bad Case</option><option value="reject">忽略</option></select>
      <button disabled={busy}>提交审核</button>
    </form>:<>
      <p>{item.reviewer} · {item.note}</p>
      {item.status==="accepted" && <button disabled={busy} onClick={()=>void submit()}>{exported?"再次下载回归提案":"导出回归提案"}</button>}
    </>}
    {error && <p role="alert">{error}</p>}
  </>;
}

export function QualityDashboard({mode,openTrace}:{mode:"searches"|"cases";openTrace:(id:string)=>void}) {
  const search=mode==="searches";
  const [day,setDay]=useState(dateNow);
  const [status,setStatus]=useState("unreviewed");
  const [page,setPage]=useState(0);
  const [revision,reload]=useState(0);
  const [result,setResult]=useState<{key:string;rows?:Search[]|Candidate[];more?:boolean;error?:string}>();
  const path=mode+"?"+(search?"day="+day:"status="+status)+"&page="+page;
  const key=path+"/"+revision;
  useEffect(()=>{
    const controller=new AbortController();
    const signal=controller.signal;
    if(day) void request(path,signal).then(data=>{
      if(!signal.aborted) setResult({...data,key});
    }).catch(e=>{if(!signal.aborted)setResult({key,error:e.message});});
    return ()=>controller.abort();
  },[path,key,day]);
  const current=result?.key===key?result:undefined;
  const refresh=()=>reload(v=>v+1);
  return <section className="ev-online">
    <div className="ev-toolbar">{search?<label>北京时间 <input type="date" value={day} max={dateNow()} onChange={e=>{setPage(0);setDay(e.target.value);}}/></label>:
      Object.entries(statuses).map(([value,title])=><button key={value} aria-pressed={status===value} onClick={()=>{setPage(0);setStatus(value);}}>{title}</button>)}
      <button onClick={refresh}>刷新</button>
    </div>
    <p className="ev-caption">{search?"本地检索快照 · 仅记录接入后的商品搜索 · 分数按来源分别展示，不能跨模型直接比较。":
      "本地候选 · 检索异常自动收集，评分异常在查看 Trace 时收集。提交后不可覆盖，确认后可导出提案，不会改动正式测试集。"}</p>
    {!day?<p>请选择日期。</p>:!current?<p>读取本地证据中…</p>:current.error?<p role="alert">{current.error}</p>:
      !current.rows?.length?<div className="ev-card ev-empty">{search?"当日暂无检索记录。":"暂无"+statuses[status]+"的样本。"}</div>:
      current.rows.map((item,i)=>{
        const ev="evidence" in item?item.evidence:item;
        return <article key={item.id} className="ev-card">
          <div className="ev-heading"><strong>{ev.time.slice(0,19).replace("T"," ")}</strong>
            {ev.strategy && <span className="ev-tag">{ev.strategy}</span>}
            <button className="ev-link" title={ev.trace_id} onClick={()=>openTrace(ev.trace_id)}>Trace {ev.trace_id.slice(0,12)} ↗</button>
          </div>
          {"evidence" in item?<><p><b>{label(ev.signals)}</b> {ev.top_k && " · Top "+ev.top_k}</p>
            {ev.rank_changes?.map(row=><p key={row.product}>{row.product}　#{row.before} → #{row.after}　重排分 {number(row.rerank)}</p>)}
            {ev.scores && <ScoreStrip scores={ev.scores}/>}
            <Decision item={item} refresh={refresh}/></>:<Ranking item={item} index={i} expanded={i===0}/>}
        </article>;
      })}
    {(page>0 || current?.more) && <div className="ev-pages ev-toolbar"><button disabled={!page} onClick={()=>setPage(page-1)}>上一页</button>
      第 {page+1} 页<button disabled={!current?.more} onClick={()=>setPage(page+1)}>下一页</button></div>}
  </section>;
}
