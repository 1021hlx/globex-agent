import type { ProductCard } from "../types";
import { skuOffer } from "./skuOffer";

export function selectedSku(product: ProductCard) {
  const matches = product.skus.filter(sku => sku.sku_id === product.default_sku_id);
  return matches.length === 1 ? matches[0] : undefined;
}

export function comparisonEntry(product: ProductCard, items: unknown) {
  const sku = selectedSku(product);
  const result = sku && skuOffer(items, product.product_id, sku.sku_id);
  const quote = result?.status === "verified" ? {
    amount: result.offer.unit_price_minor as number,
    currency: result.offer.currency as string,
    stock: result.offer.stock as number,
  } : null;
  const status = result?.status === "unavailable" ? "不可售" :
    !quote ? "报价待确认" : quote.stock ? `可用 ${quote.stock}` : "售罄";
  return { product, sku, quote, status };
}

export type ComparisonEntry = ReturnType<typeof comparisonEntry>;

export function comparePrices(entries: ComparisonEntry[]) {
  const priced = entries.flatMap(({ product, quote }) =>
    quote && quote.stock > 0 ? [{ ...quote, product }] : []);
  if (priced.length < 2) return { reason: "至少需要两件有货且已核价的商品才能比较价格。" };
  if (new Set(priced.map(row => row.currency)).size > 1)
    return { reason: "报价币种不同，暂不计算价差。" };
  const lowest = Math.min(...priced.map(row => row.amount));
  const highest = Math.max(...priced.map(row => row.amount));
  return {
    lowest, highest, currency: priced[0].currency, count: priced.length,
    winners: priced.filter(row => row.amount === lowest).map(row => row.product.title),
  };
}

// 仅解释这批卡片中能够复核的事实，不把检索分数转换成匹配率。
export type Conditions = Record<string, { source?: string; value?: string; currency?: string }>;
export function productReasons(product: ProductCard, batch: ProductCard[], conditions?: Conditions) {
  const sku = selectedSku(product);
  if (!sku || sku.stock <= 0) return ["该规格的库存需要重新核验"];
  const facts: string[] = [];
  const budget = conditions?.budget;
  if (budget?.currency === product.currency && Number(budget.value) > 0 && product.price_major > 0)
    facts.push(`商品单价${product.price_major <= Number(budget.value) ? "未超过" : "高于"}预算 ${budget.value} ${budget.currency}，不含运税`);
  const peers = batch.filter(other => other.category === product.category &&
    other.currency === product.currency && (selectedSku(other)?.stock ?? 0) > 0 &&
    Number.isFinite(other.price_major) && other.price_major > 0);
  if (peers.length > 1 && peers.some(other => other.price_major > product.price_major)
      && peers.every(other => other.price_major >= product.price_major))
    facts.push(`本页 ${peers.length} 款同类有货商品中，所选规格单价最低`);
  const destination = conditions?.destination?.value || product.landed_price?.ship_to;
  if (destination && product.ships_to?.includes(destination))
    facts.push(`支持配送至 ${destination}`);
  const weights = peers.map(other => other.weight_kg);
  if (product.weight_kg && weights.length > 1 &&
      weights.every(weight => weight && weight >= product.weight_kg!) &&
      weights.some(weight => weight && weight > product.weight_kg!))
    facts.push(`同类候选中重量最轻，${product.weight_kg} kg`);
  if (product.highlights[0]) facts.push("目录亮点 · " + product.highlights[0]);
  if (!facts.length) facts.push(`所选规格有货，可用 ${sku.stock} 件`);
  return facts;
}
