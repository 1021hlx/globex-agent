import { useEffect, useState } from "react";
import type { ProductCard } from "../types";
import { comparisonEntry, comparePrices, selectedSku } from "../lib/shoppingInsights";
import "./shoppingInsights.css";
import Modal from "./Modal";
import { money, ProductImage } from "./ProductCards";
import { ProductImageCaption } from "./CatalogMedia";
export default function ProductComparison({
  products,
  request,
  onClose,
}: {
  products: ProductCard[];
  request: (path: string, method: string, body: Record<string, unknown>) => Promise<Record<string, unknown>>;
  onClose: () => void;
}) {
  const [attempt, setAttempt] = useState(0);
  const [reply, setReply] = useState<{ items: unknown; products: ProductCard[]; attempt: number }>();
  const [differences, setDifferences] = useState(false);
  useEffect(() => {
    let active = true;
    const items = products.flatMap(product => {
      const sku = selectedSku(product);
      return sku ? [{ product_id: product.product_id, sku_id: sku.sku_id }] : [];
    });
    const save = (value: unknown) => {
      if (active) setReply({ items: value, products, attempt });
    };
    if (items.length) void request("/offers", "POST", { items }).then(data => save(data.items)).catch(() => save(null));
    else save([]);
    return () => { active = false; };
  }, [attempt, products, request]);
  const ready = reply?.products === products && reply.attempt === attempt;
  const entries = products.map(product => comparisonEntry(product, ready ? reply.items : null));
  const prices = comparePrices(entries);
  const rows = [
    { label: "库存", values: entries.map(entry => ready ? entry.status : "核价中") },
    { label: "分类", values: products.map(p => p.category) },
    { label: "重量", values: products.map(p => p.weight_kg ? `${p.weight_kg} kg` : "未提供") },
    { label: "材质", values: products.map(p => p.material_tags?.join("、") || "未提供") },
    { label: "可配送至", values: products.map(p => p.ships_to?.join("、") || "待核验") },
    { label: "商品特点", values: products.map(p => p.highlights.slice(0, 3).join("；") || "未提供") },
    { label: "可选规格", values: products.map(p => p.skus.map(s => s.spec).join(" / ") || "未提供") },
    { label: "商品评分", values: products.map(p => p.rating_summary
      ? `★ ${p.rating_summary.average.toFixed(1)}（${p.rating_summary.review_count} 条${p.rating_is_live ? "" : " · 样例"}）` : "未提供") },
  ];
  return (
    <Modal title="商品比较" onClose={onClose}>
      <section className="product-comparison">
      <h2>比较所选规格</h2>
      <div className="compare-insight" role="status">
        {!ready ? "正在核对最新报价…" : !Array.isArray(reply.items) ? "核价失败，请刷新报价。" :
          prices.reason !== undefined ? prices.reason :
          prices.highest === prices.lowest ? `${prices.count} 件在售商品的单价相同。` :
          `在 ${prices.count} 件有货商品中，${prices.winners.join("、")} 单价最低，较最高价低 ${money((prices.highest - prices.lowest) / 100, prices.currency)}。`}
      </div>
      <div className="compare-controls">
        <label><input type="checkbox" checked={differences} onChange={event => setDifferences(event.target.checked)}/> 隐藏相同参数</label>
        <button type="button" disabled={!ready} onClick={() => setAttempt(n => n + 1)}>刷新报价</button>
      </div>
      <p className="comparison-swipe-hint">左右滑动，查看不同商品</p>
      <div className="comparison-scroll" role="region" aria-label="商品参数比较表，可左右滚动" tabIndex={0}>
        <table className="compare-table">
          <thead>
            <tr>
              <th scope="col">商品</th>
              {products.map((product) => (
                <th scope="col" key={product.product_id}>
                  <ProductImage product={product} />
                  <strong>{product.title}</strong>
                  <small className="comparison-image-caption"><ProductImageCaption product={product} /></small>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            <tr>
              <th scope="row">商品价</th>
              {entries.map(({product, quote}) => (
                <td key={product.product_id}>
                  <span className="compare-price">
                    {quote ? money(quote.amount / 100, quote.currency) : ready ? "—" : "核价中"}
                  </span>
                  {quote && quote.stock > 0 && prices.lowest !== undefined && prices.lowest !== prices.highest &&
                    <small className="price-gap">{quote.amount === prices.lowest ? "最低价" :
                      `多 ${money((quote.amount - prices.lowest) / 100, quote.currency)}`}</small>}
                </td>
              ))}
            </tr>
            <tr>
              <th scope="row">报价规格</th>
              {products.map((p) => (
                <td key={p.product_id}>
                  {selectedSku(p)?.spec || "待选择"}<br/>{selectedSku(p)?.sku_id}
                </td>
              ))}
            </tr>
            {rows.filter(row => !differences || new Set(row.values).size > 1).map(row => (
              <tr key={row.label}>
                <th scope="row">{row.label}</th>
                {row.values.map((value, i) => <td key={products[i].product_id}>{value}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="drawer-note comparison-note">
        按所选规格的商品单价比较，运费和税费另计。售罄及未核价的规格不参与价差计算。
      </p>
      </section>
    </Modal>
  );
}
