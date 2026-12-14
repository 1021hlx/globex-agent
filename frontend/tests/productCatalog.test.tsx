// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import App from "../src/App";

const product = {
  product_id: "P101", title: "保温杯", brand: "Globex", category: "旅行", origin_country: "CN",
  description: "便携杯", highlights: [], ships_to: ["CN"], default_sku_id: "P101-S1",
  skus: [{ sku_id: "P101-S1", spec: "蓝色" }, { sku_id: "P101-S2", spec: "黑色" }, { sku_id: "P101-S3", spec: "白色" }],
  quote: { status: "in_stock", unit_price_minor: 8900, currency: "CNY", stock: 8 },
};
let host: HTMLDivElement, root: Root, requested: URL[];

beforeEach(() => {
  (globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;
  localStorage.clear();
  sessionStorage.clear();
  vi.stubGlobal("scrollTo", vi.fn());
  requested = [];
  vi.stubGlobal("fetch", async (input: string) => {
    const url = new URL(input, window.location.href);
    requested.push(url);
    if (url.pathname.endsWith("/catalog")) {
      const page = Number(url.searchParams.get("page") ?? 1);
      const filtered = url.searchParams.has("category") || url.searchParams.has("q");
      const products = page === 2 ? [{ ...product, product_id: "P102", title: "随行杯", quote: { status: "pending" } }] : [product];
      return Response.json({ items: products, categories: ["旅行", "数码"], total: filtered ? 1 : 13, page, page_size: 12 });
    }
    if (url.pathname.endsWith("/offers")) return Response.json({ items: [
      { product_id: "P101", sku_id: "P101-S1", available: true, unit_price_minor: 8900, currency: "CNY", stock: 8 },
      { product_id: "P101", sku_id: "P101-S2", available: true, unit_price_minor: 9900, currency: "CNY", stock: 0 },
      { product_id: "P101", sku_id: "P101-S3", available: false },
    ] });
    return Response.json({});
  });
  host = document.createElement("div"); document.body.append(host); root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount()); host.remove(); vi.unstubAllGlobals();
});

function button(label: string) {
  const found = [...document.querySelectorAll("button")].find(item => item.textContent?.trim() === label);
  expect(found, `应存在「${label}」按钮`).toBeDefined();
  return found!;
}

async function click(element: HTMLElement) {
  await act(async () => element.click());
}

async function openCatalog() {
  await act(async () => root.render(<App />));
  await click(button("商品展示"));
}

it("从工作台浏览目录并换页，筛选回到第一页且不发起对话", async () => {
  await openCatalog();
  expect(host.querySelector("main h1")?.textContent).toBe("商品展示");
  expect(host.textContent).toContain("89.00");
  await click(button("下一页"));
  expect(host.textContent).toContain("随行杯");
  expect(host.textContent).toContain("报价待确认");
  const select = host.querySelector("select")!;
  await act(async () => {
    select.value = "旅行";
    select.dispatchEvent(new Event("change", { bubbles: true }));
  });
  const search = host.querySelector<HTMLInputElement>('input[type="search"]')!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(search, "P101-S2");
    search.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await click(button("搜索商品"));
  expect(requested.at(-1)?.searchParams.get("page")).toBe("1");
  expect(requested.at(-1)?.searchParams.get("category")).toBe("旅行");
  expect(requested.at(-1)?.searchParams.get("q")).toBe("P101-S2");
  expect(host.textContent).toContain("保温杯");
  expect(requested.some(url => url.pathname.endsWith("/ag-ui/run"))).toBe(false);
});

it("商品详情随规格切换价格并区分售罄与不可售", async () => {
  await openCatalog();
  await click(button("保温杯"));
  const detail = document.querySelector('[role="dialog"]')!;
  expect(detail.querySelector(".detail-price")?.textContent).toContain("89.00");
  const soldOut = detail.querySelector<HTMLInputElement>('input[value="P101-S2"]')!;
  await click(soldOut);
  expect(detail.querySelector(".detail-price")?.textContent).toContain("99.00");
  expect(soldOut.closest("label")?.textContent).toContain("售罄");
  expect(button("准备下单意向").disabled).toBe(true);
  const unlisted = detail.querySelector<HTMLInputElement>('input[value="P101-S3"]')!;
  await click(unlisted);
  expect(detail.querySelector(".detail-price")?.textContent).toBe("不可售");
  expect(unlisted.closest("label")?.textContent).toContain("不可售");
});
