import { useCallback, useEffect, useRef, useState } from "react";
import type { WorkspaceRequest } from "./BuyerWorkspace";
import { money } from "./ProductCards";
import "./priceWatch.css";

type Alert = {
  id: string; product_id: string; sku_id: string; title: string; spec: string;
  currency: string; target_minor: number; reached_at: number | null; reached_minor: number | null;
};
type Offer = Pick<Alert,"product_id"|"sku_id"|"currency"|"title"> & {
  merchant: string; unit_price_minor: number; current: boolean;
};

export function usePriceAlerts(request: WorkspaceRequest, enabled: boolean) {
  const [items, setItems] = useState<Alert[]>([]);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const version = useRef(0), writing = useRef(false);
  const update = useCallback(async (method = "GET", suffix = "", body?: Record<string, unknown>) => {
    if (!enabled || writing.current) return;
    const id = ++version.current;
    writing.current = method !== "GET";
    if (writing.current) setBusy(true);
    try {
      const data = await request("/price-alerts" + suffix, method, body);
      if (id !== version.current) return;
      if (!Array.isArray(data.items)) throw new Error("提醒数据不可用");
      setItems(data.items);
      setMessage(data.skipped ? data.skipped + " 条暂无同币种有货报价，稍后自动重试。" :
        method === "POST" ? "已核对最新报价" : "");
      return true;
    } catch {
      if (id === version.current) setMessage("操作失败，请确认登录状态与商品报价后重试。");
    } finally {
      if (id === version.current) { writing.current = false; setBusy(false); }
    }
  }, [request, enabled]);
  useEffect(() => {
    if (!enabled) return;
    const read = () => { if (!document.hidden) void update(); };
    void update();
    document.addEventListener("visibilitychange", read);
    window.addEventListener("focus", read);
    const timer = window.setInterval(read, 30000);
    return () => {
      ++version.current;
      document.removeEventListener("visibilitychange", read);
      window.removeEventListener("focus", read);
      window.clearInterval(timer);
    };
  }, [enabled, update]);
  return { items, update, busy, message, enabled, reached: items.filter(item => item.reached_at).length };
}

export type Watch = ReturnType<typeof usePriceAlerts>;

export function PriceInbox({watch}: {watch: Watch}) {
  return <section className="price-inbox">
    <header><h2>降价提醒</h2>
      <button disabled={watch.busy} onClick={() => void watch.update("POST", "/check")}>立即核价</button></header>
    <p>服务运行时每 5 分钟核价。首次达到目标单价后保留记录，不含运费及税费。</p>
    <p role="status">{watch.message}</p>
    {!watch.items.length && <p>在商品详情选择规格，输入目标价即可开启提醒。</p>}
    {watch.items.map(item => <article key={item.id}>
      <div><strong>{item.title} · {item.spec}</strong><small>{item.sku_id} · 目标 {money(item.target_minor/100, item.currency)} {item.currency}</small>
      {item.reached_at && item.reached_minor ?
        <b>已达标 · {money(item.reached_minor/100,item.currency)} · {new Date(item.reached_at*1000).toLocaleString("zh-CN")}</b> :
        <span>监测中</span>}</div>
      <button disabled={watch.busy} onClick={() => void watch.update("DELETE", "/"+item.id)}>移除</button>
    </article>)}
  </section>;
}

export function PriceWatch({productId,skuId,currency,request,watch,login}: {
  productId:string; skuId:string; currency:string; request:WorkspaceRequest; watch:Watch; login?:()=>void;
}) {
  const [options,setOptions] = useState<Offer[]>();
  const [error,setError] = useState("");
  const [target,setTarget] = useState("");
  const [notice,setNotice] = useState("");
  const saved = watch.items.find(row=>row.product_id===productId && row.sku_id===skuId && row.currency===currency);
  useEffect(()=>{
    let active = true;
    const query = new URLSearchParams({product_id:productId,sku_id:skuId});
    void request("/catalog/equivalents?"+query).then(data=>{
      if (!active) return;
      if (data.status==="unverified") setError("当前规格报价暂时无法核验。");
      else setOptions((data.items as Offer[]).filter(row=>row.currency===currency));
    }).catch(()=>{if(active)setError("同款报价暂时不可用。");});
    return ()=>{active=false;};
  },[request,productId,skuId,currency]);
  return <section className="price-watch">
    <h3>同款比价 <small>同规格 · 同币种 · 有货单价</small></h3>
    {error || (!options ? "正在核价…" : options.length<2 ? "暂无其他可核验的同款报价。" :
      options.map(row=><div key={row.sku_id} className="price-option">
        <span>{row.current?"当前 · ":""}{row.merchant || row.title} · {row.sku_id}</span>
        <strong>{money(row.unit_price_minor/100,row.currency)}</strong>
      </div>))}
    {watch.enabled ? <form onSubmit={async event=>{
      event.preventDefault();
      const minor = Math.round(Number(target)*100);
      if (!Number.isSafeInteger(minor) || minor<=0) return;
      const ok = await watch.update("PUT","",{product_id:productId,sku_id:skuId,currency,target_minor:minor});
      setNotice(ok?"已保存，可在「订单与收藏」查看。":"保存失败，请刷新报价后重试。");
      if(ok)setTarget("");
    }}>
      <label>目标单价（{currency}）<input type="number" step="0.01" min="0.01" max="999999999.99" required
        value={target} onChange={event=>{setTarget(event.target.value);setNotice("");}}
        placeholder={saved?String(saved.target_minor/100):"输入目标价"}/></label>
      <button disabled={watch.busy}>{saved?"更新目标":"设置降价提醒"}</button>
    </form> : login && <div><button type="button" onClick={login}>登录后设置降价提醒</button></div>}
    {saved && <small>目标 {money(saved.target_minor/100,currency)} · {saved.reached_at?"已达标":"监测中"}</small>}
    <div role="status">{notice}</div>
  </section>;
}
