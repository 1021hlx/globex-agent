// 与领域 Money 支持的报价币种一致。单个规格的异常不能覆盖其它规格。
const supported = new Set(["USD", "EUR", "GBP", "JPY", "CNY", "HKD", "AUD", "CAD", "SGD"]);

export function skuOffer(items: unknown, productId: string, skuId: string) {
  const matches = Array.isArray(items)
    ? items.filter(row => row?.product_id === productId && row.sku_id === skuId)
    : [];
  const offer = matches.length === 1 ? matches[0] : null;
  if (offer?.available === false &&
      (offer.reason == null || ["ITEM_UNAVAILABLE", "ITEM_OFF_SHELF"].includes(offer.reason))) {
    return { status: "unavailable" } as const;
  }
  if (offer?.available !== true || !supported.has(offer.currency) ||
      !Number.isSafeInteger(offer.unit_price_minor) || offer.unit_price_minor <= 0 ||
      !Number.isSafeInteger(offer.stock) || offer.stock < 0) {
    return { status: "pending" } as const;
  }
  return { status: "verified", offer } as const;
}
