import { describe, it, expect } from "vitest";
import { comparePrices, comparisonEntry, productReasons, selectedSku } from "../src/lib/shoppingInsights";
import type { ProductCard } from "../src/types";

function card(id:string, price:number):ProductCard {
  return { product_id:id, title:id, brand:"测试", category:"背包", origin_country:"CN", score:1,
    default_sku_id:id+"-S1", price_major:price, currency:"CNY", highlights:[], ships_to:["JP"],
    skus:[{sku_id:id+"-S1",spec:"黑色",price_major:price,currency:"CNY",stock:2}] };
}
const a = card("P1",180), b = card("P2",205);
const offer = (id:string,price:number,currency="CNY",stock=1) => ({
  product_id:id,sku_id:id+"-S1",available:true,unit_price_minor:price,currency,stock,
});

describe("报价与推荐依据",()=>{
  it("只用当前规格的实时有效报价，支持最低价并列",()=>{
    const items=[offer("P1",26000),offer("P2",15000),offer("P3",15000)];
    const result=comparePrices([a,b,card("P3",170)].map(p=>comparisonEntry(p,items)));
    expect(result.winners).toEqual(["P2","P3"]);
    expect(result.highest).toBe(26000);
    expect(result.lowest).toBe(15000);
  });
  it("跨币种、失效、售罄、重复或错规格均不计算价差",()=>{
    const first=comparisonEntry(a,[offer("P1",20000)]);
    for(const items of [[],[offer("P2",90,"USD")],[offer("P2",1,"CNY",0)],
        [offer("P2",150),offer("P2",110)],[{...offer("P2",50),sku_id:"P2-S2"}]]){
      expect(comparePrices([first,comparisonEntry(b,items)]).lowest).toBeUndefined();
    }
    expect(selectedSku({...a,skus:[...a.skus,...a.skus]})).toBeUndefined();
  });
  it("只解释明确币种的预算和已知配送范围",()=>{
    const reasons=productReasons(a,[a,b],{budget:{currency:"CNY",value:"200"},destination:{value:"JP"}});
    expect(reasons.join(" ")).toContain("未超过预算");
    expect(reasons).toContain("支持配送至 JP");
    expect(productReasons(a,[a,b],{budget:{currency:"USD",value:"200"}}).join(" ")).not.toContain("预算");
  });
});
