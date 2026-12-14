import { useEffect, useState, type FormEvent } from "react";
import type { ProductCard } from "../types";
import { ProductImageCaption } from "./CatalogMedia";
import Icon from "./Icon";
import { money, ProductImage } from "./ProductCards";
import "./productCatalog.css";

type CatalogQuote =
  | { status: "in_stock" | "sold_out"; unit_price_minor: number; currency: string; stock: number }
  | { status: "pending" | "unavailable" };

type CatalogProduct = Pick<ProductCard,
  "product_id" | "title" | "brand" | "origin_country" | "category" | "default_sku_id" |
  "description" | "highlights" | "ships_to"
> & { skus: Pick<ProductCard["skus"][number], "sku_id" | "spec">[]; quote: CatalogQuote };

type CatalogPage = { items: CatalogProduct[]; categories: string[]; total: number; page: number; page_size: number };

const emptyQuery = { page: 1, q: "", category: "" };

function hasPrice(quote: CatalogQuote): quote is Extract<CatalogQuote, { unit_price_minor: number }> {
  return quote.status === "in_stock" || quote.status === "sold_out";
}

function detailProduct({ quote, ...product }: CatalogProduct): ProductCard {
  // 目录只带列表默认规格的报价，详情用规格编号重新读取所有报价。
  const currency = hasPrice(quote) ? quote.currency : "CNY";
  return {
    ...product,
    currency,
    price_major: hasPrice(quote) ? quote.unit_price_minor / 100 : Number.NaN,
    score: 0,
    skus: product.skus.map(sku => ({ ...sku, currency, price_major: Number.NaN, stock: 0 })),
  };
}

export default function ProductCatalog({ request, onDetail }: {
  request: (path: string) => Promise<Record<string, unknown>>;
  onDetail: (product: ProductCard) => void;
}) {
  const [query, setQuery] = useState(emptyQuery);
  const [keyword, setKeyword] = useState("");
  const [result, setResult] = useState<CatalogPage | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    const params = new URLSearchParams({ page: String(query.page) });
    if (query.q) params.set("q", query.q);
    if (query.category) params.set("category", query.category);
    setLoading(true);
    setError("");
    void request(`/catalog?${params}`).then(data => {
      if (!Array.isArray(data.items) || !Array.isArray(data.categories) ||
          typeof data.total !== "number" || typeof data.page !== "number" ||
          typeof data.page_size !== "number" || data.page_size < 1) {
        throw new Error("商品目录返回格式无效");
      }
      if (active) setResult(data as CatalogPage);
    }).catch(reason => {
      if (active) setError(reason instanceof Error ? reason.message : "暂时无法读取商品目录");
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, [attempt, query, request]);

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setQuery(current => ({ ...current, q: keyword.trim(), page: 1 }));
  }

  function goTo(page: number) {
    setQuery(current => ({ ...current, page }));
    window.scrollTo({ top: 0 });
  }

  const lastPage = result && Math.max(1, Math.ceil(result.total / result.page_size));

  return (
    <section className="product-catalog" aria-label="商品目录">
      <form className="product-catalog-filters" role="search" aria-label="搜索商品目录" onSubmit={search}>
        <label>
          <span>商品关键词</span>
          <input type="search" placeholder="名称、品牌或商品编号" maxLength={100} value={keyword}
            onChange={event => setKeyword(event.target.value)} />
        </label>
        <label>
          <span>商品分类</span>
          <select value={query.category} onChange={event => setQuery({ ...query, category: event.target.value, page: 1 })}>
            <option value="">全部分类</option>
            {result?.categories.map(category => <option key={category}>{category}</option>)}
          </select>
        </label>
        <button className="catalog-search" type="submit"><Icon name="search" />搜索商品</button>
      </form>

      <div aria-busy={loading}>
        {loading && <p className="product-catalog-notice" role="status">正在读取商品目录…</p>}
        {error && <div className="product-catalog-notice">
          <p role="alert">{error}</p>
          <button type="button" onClick={() => setAttempt(value => value + 1)}>重试</button>
        </div>}
        {!loading && !error && result && <>
          <p className="product-catalog-count" role="status">共 {result.total} 件商品</p>
          {result.items.length ? <div className="product-catalog-grid">
            {result.items.map(product => {
              const { quote } = product;
              const spec = product.skus.find(sku => sku.sku_id === product.default_sku_id)?.spec;
              return <article className="product-catalog-card" key={product.product_id}>
                <figure>
                  <div className="product-catalog-image"><ProductImage product={product} /></div>
                  <figcaption><ProductImageCaption product={product} /></figcaption>
                </figure>
                <div className="product-catalog-card-body">
                  <p className="product-catalog-category">{product.category}{product.brand && ` · ${product.brand}`}</p>
                  <h2><button type="button" onClick={() => onDetail(detailProduct(product))}>{product.title}</button></h2>
                  <p className="product-catalog-spec">{spec}</p>
                  <div className="product-catalog-quote">
                    {hasPrice(quote) && <strong>{money(quote.unit_price_minor / 100, quote.currency)}</strong>}
                    <span data-status={quote.status}>{quote.status === "in_stock" ? `可用 ${quote.stock}` :
                      quote.status === "sold_out" ? "售罄" : quote.status === "unavailable" ? "不可售" : "报价待确认"}</span>
                  </div>
                </div>
              </article>;
            })}
          </div> : <div className="product-catalog-notice">
            <p>{query.q || query.category ? "没有符合条件的商品。" : "商品目录暂无商品。"}</p>
            {(query.q || query.category) && <button type="button" onClick={() => { setKeyword(""); setQuery(emptyQuery); }}>清除筛选</button>}
          </div>}
          {lastPage !== null && lastPage > 1 && <nav className="product-catalog-pagination" aria-label="商品列表分页">
            <button type="button" disabled={result.page <= 1} onClick={() => goTo(result.page - 1)}>上一页</button>
            <span>第 {result.page} / {lastPage} 页</span>
            <button type="button" disabled={result.page >= lastPage} onClick={() => goTo(result.page + 1)}>下一页</button>
          </nav>}
        </>}
      </div>
    </section>
  );
}
