// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import App from "../src/App";

vi.mock("../src/hooks/useCommerceAgent", async importOriginal => {
  const { useCommerceAgent } = await importOriginal<typeof import("../src/hooks/useCommerceAgent")>();
  const products = ["A", "B", "C"].map(product_id => ({
    product_id, title: "耳机" + product_id, price_major: 99, currency: "CNY",
    category: "数码", brand: "demo", origin_country: "CN", highlights: [], skus: [], score: 1,
  }));
  const messages = [{ role: "user", content: "耳机", id: "1" }];
  return { useCommerceAgent: () => ({ ...useCommerceAgent(), products, messages }) };
});

it("关闭比较时移除已选栏和勾选，保留搜索结果并允许再次比较", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("scrollTo", vi.fn());
  Element.prototype.scrollIntoView = vi.fn();
  vi.stubGlobal("fetch", async () => Response.json({ sessions: [], skills: [], confirmations: [] }));
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () => root.render(<App />));
    const boxes = host.querySelectorAll<HTMLInputElement>(".compare-check input");
    expect(boxes).toHaveLength(3);
    for (const close of ["button", "escape", "backdrop"]) {
      for (const box of Array.from(boxes).slice(0, 2)) await act(async () => box.click());
      await act(async () => host.querySelector<HTMLButtonElement>(".compare-go")!.click());
      expect(host.querySelector(".product-comparison")).not.toBeNull();
      await act(async () => {
        if (close === "button") host.querySelector<HTMLButtonElement>(".close-modal")!.click();
        if (close === "escape") document.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape"}));
        if (close === "backdrop") host.querySelector(".overlay")!.dispatchEvent(new MouseEvent("mousedown", {bubbles: true}));
      });
      expect(host.querySelector(".product-comparison, .compare-bar, .compare-check input:checked")).toBeNull();
      expect(host.querySelectorAll(".compare-check input")).toHaveLength(3);
    }
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});
