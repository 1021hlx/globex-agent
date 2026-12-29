import { useEffect, useState } from "react";
import type { ProductCard } from "../types";
import Icon from "./Icon";
import { ProductImageCaption } from "./CatalogMedia";
import { skuOffer } from "../lib/skuOffer";
import Modal from "./Modal";
import { money, ProductImage } from "./ProductCards";
import "./productDetail.css";
import { PriceWatch, type Watch } from "./PriceWatch";

type SharedMediaRef={asset_id:string;item_id:string;role:string;alt?:string};

export default function ProductDetail({
  product: initialProduct,
  busy,
  onClose,
  onCompare,
  onAsk,
  onPrepare,
  request,
  watch,
  login,
}: {
  watch?: Watch;
  login?: () => void;
  product: ProductCard;
  busy: boolean;
  onClose: () => void;
  onCompare: (product: ProductCard) => void;
  onAsk: (query: string) => void;
  onPrepare: (product: ProductCard, skuId: string) => void;
  request?: (path:string,method?:string,body?:Record<string,unknown>)=>Promise<any>;
}) {
  const [product,setProduct]=useState(initialProduct);
  const [sharedBySku,setSharedBySku]=useState<Record<string,SharedMediaRef[]>>({});
  const [pending,setPending]=useState<Set<string>>(new Set());
  const [sharedImage,setSharedImage]=useState("");
  const [imageError,setImageError]=useState("");
  const [quoteState,setQuoteState]=useState(request?"loading":"ready"),[quoteError,setQuoteError]=useState("");
  useEffect(()=>{
    if(!request)return;
    let active=true;setQuoteState("loading");setQuoteError("");setSharedBySku({});
    void request("/offers","POST",{items:initialProduct.skus.map(sku=>({product_id:initialProduct.product_id,sku_id:sku.sku_id}))}).then(reply=>{
      if(!Array.isArray(reply.items))throw new Error("当前报价格式无效");
      const unknown=new Set<string>();
      const media:Record<string,SharedMediaRef[]>={};
      const skus=initialProduct.skus.map(sku=>{
        const result=skuOffer(reply.items, initialProduct.product_id, sku.sku_id);
        if(result.status!=="verified"){
          if(result.status==="pending")unknown.add(sku.sku_id);
          return {...sku,stock:0,price_major:Number.NaN,sales_channels:undefined};
        }
        const {offer}=result;
        if(Array.isArray(offer.media_refs)){
          media[sku.sku_id]=offer.media_refs.filter((ref:SharedMediaRef)=>ref?.item_id===offer.item_id&&/^asset-[0-9a-f]{64}$/.test(ref.asset_id));
        }
        return {...sku,stock:offer.stock,price_major:offer.unit_price_minor/100,currency:offer.currency,sales_channels:offer.sales_channels};
      });
      if(active){
        setPending(unknown);setSharedBySku(media);setProduct({...initialProduct,skus,landed_price:undefined});setQuoteState("ready");
      }
    }).catch(error=>{if(active){setQuoteState("error");setQuoteError(error instanceof Error?error.message:"暂时无法读取当前报价");}});
    return()=>{active=false;};
  },[initialProduct,request]);
  const [skuId, setSkuId] = useState(
    product.default_sku_id || product.skus[0]?.sku_id || "",
  );
  const sku = product.skus.find((item) => item.sku_id === skuId),
    landed = product.landed_price;
  const price = sku?.price_major ?? product.price_major;
  const quoteReady = quoteState === "ready";
  const sharedRefs=sharedBySku[skuId]||[];
  const sharedRef=sharedRefs.find(ref=>ref.role==="main")||sharedRefs[0];
  useEffect(()=>{
    setSharedImage("");setImageError("");
    if(!request||!sharedRef)return;
    let active=true;
    void request(`/shared-media/${sharedRef.asset_id}?item_id=${encodeURIComponent(sharedRef.item_id)}`).then(result=>{
      if(result.assetId!==sharedRef.asset_id||result.itemId!==sharedRef.item_id||!['image/png','image/jpeg','image/webp'].includes(String(result.contentType))||typeof result.contentBase64!=='string'||result.contentBase64.length>5600000||!/^[A-Za-z0-9+/]+={0,2}$/.test(result.contentBase64))throw new Error('共享图片回执无效');
      if(active)setSharedImage(`data:${result.contentType};base64,${result.contentBase64}`);
    }).catch(()=>{if(active)setImageError('商家商品图片暂不可用，请稍后重试。');});
    return()=>{active=false;};
  },[request,sharedRef?.asset_id,sharedRef?.item_id]);
  const canShowLanded =
    quoteState === "ready" &&
    skuId === product.default_sku_id &&
    landed &&
    !landed.unavailable_reason &&
    Number.isFinite(landed.landed_total_major);
  return (
    <Modal title={`${product.title} 商品详情`} drawer onClose={onClose}>
      <section className="product-detail" aria-label="商品信息与规格">
        <div className="detail-heading">商品详情</div>
        <div className="detail-scroll">
        <div className="detail-summary">
          <figure className="detail-image">
            <div className="detail-thumbnail">
              {sharedRef ? sharedImage ? <img src={sharedImage} alt={sharedRef.alt||product.title} data-asset-id={sharedRef.asset_id}/> : <span role="status">{imageError||'正在读取商家商品图片…'}</span> : <ProductImage product={product} />}
            </div>
            <figcaption>
              {sharedRef ? '商家商品图片 · 共享素材' : <ProductImageCaption product={product} />}
            </figcaption>
          </figure>
          <div className="detail-summary-copy">
            <div className="detail-brand">{product.brand || product.category}</div>
            <h2>{product.title}</h2>
            <div className="detail-price-row">
              <strong className="detail-price">
                {!quoteReady || pending.has(skuId) ? "报价待确认" : !Number.isFinite(price) ? "不可售" :
                  money(price, sku?.currency ?? product.currency)}
              </strong>
              <span className="detail-price-kind">当前规格商品价</span>
            </div>
          </div>
        </div>
        <p className="detail-description">
          {product.description || product.highlights.join("；")}
        </p>
        {product.skus.length > 0 && (
          <fieldset className="sku-picker">
            <legend>选择规格</legend>
            {product.skus.map((item) => (
              <label
                key={item.sku_id}
                className={skuId === item.sku_id ? "chosen" : ""}
              >
                <input
                  type="radio"
                  name="product-sku"
                  value={item.sku_id}
                  checked={skuId === item.sku_id}
                  onChange={() => setSkuId(item.sku_id)}
                />
                <span>{item.spec}</span>
                <small>
                  {!quoteReady || pending.has(item.sku_id) ? "报价待确认" : !Number.isFinite(item.price_major) ? "不可售" :
                    item.stock > 0 ? `可用 ${item.stock}` : "售罄"}
                </small>
              </label>
            ))}
          </fieldset>
        )}
        {watch && request && quoteReady && sku && sku.stock > 0 && Number.isFinite(price) &&
          <PriceWatch key={skuId} productId={product.product_id} skuId={skuId} currency={sku.currency ?? product.currency}
            request={request} watch={watch} login={login}/>}
        <dl className="detail-specs">
          <div>
            <dt>商品编号</dt>
            <dd>{product.product_id}</dd>
          </div>
          {sku && (
            <div>
              <dt>规格编号</dt>
              <dd>{sku.sku_id}</dd>
            </div>
          )}
          <div>
            <dt>商品分类</dt>
            <dd>{product.category}</dd>
          </div>
          <div>
            <dt>原产地</dt>
            <dd>{product.origin_country || "未提供"}</dd>
          </div>
          {(product.ships_to?.length ?? 0) > 0 && (
            <div>
              <dt>配送地区</dt>
              <dd>{product.ships_to?.join(" / ")}</dd>
            </div>
          )}
          {product.rating_summary && (
            <div>
              <dt>{product.rating_is_live ? "商品评分" : "评分样例"}</dt>
              <dd>
                ★ {product.rating_summary.average} ·{" "}
                {product.rating_summary.review_count} 条
              </dd>
            </div>
          )}
        </dl>
        {canShowLanded ? (
          <div className="landed-detail-panel">
            <strong>
              到手价 {money(landed.landed_total_major, landed.currency)}
            </strong>
            <span>
              小计 {money(landed.subtotal_major, landed.currency)} + 运费{" "}
              {money(landed.freight_major, landed.currency)} + 关税{" "}
              {money(landed.tariff_major, landed.currency)}
            </span>
            <small>配送至 {landed.ship_to} · 对应当前默认规格报价</small>
          </div>
        ) : (
          <p className="detail-quote-note" role="status">
            {skuId !== product.default_sku_id
              ? "已更换规格，到手价需重新查询。"
              : landed?.unavailable_reason || "到手价待目的地与规格确认。"}
          </p>
        )}
        <p className="detail-note">
          以确认单中的最终报价为准。图片与评分如标注为示意或样例，不代表实时平台信息。
        </p>
        {quoteState==="loading"&&<p role="status">正在读取当前报价与库存…</p>}
        {quoteError&&<p role="alert">{quoteError}</p>}
        </div>
        <div className="detail-actions">
          <button
            className="detail-verify"
            disabled={busy}
            onClick={() => {
              onAsk(
                `请进一步核对「${product.title}」（product_id=${product.product_id}${sku ? `，sku_id=${sku.sku_id}，规格=${sku.spec}` : ""}）的当前库存与到手价。`,
              );
              onClose();
            }}
          >
            <Icon name="chat" />
            {busy ? "正在处理中" : "核验库存与报价"}
          </button>
          <button
            className="detail-prepare"
            disabled={busy || quoteState!=="ready" || !sku || sku.stock <= 0 || !Number.isFinite(sku.price_major)}
            onClick={() => sku && onPrepare(product, sku.sku_id)}
          >
            准备下单意向
          </button>
          <button
            className="detail-compare"
            aria-label="用当前规格比较"
            disabled={!quoteReady || !sku || !Number.isFinite(price)}
            onClick={() =>
              onCompare(
                sku
                  ? {
                      ...product,
                      default_sku_id: sku.sku_id,
                      price_major: sku.price_major,
                      currency: sku.currency,
                      landed_price: canShowLanded ? landed : undefined,
                    }
                  : product,
              )
            }
          >
            <Icon name="compare" />
            比较
          </button>
        </div>
      </section>
    </Modal>
  );
}
