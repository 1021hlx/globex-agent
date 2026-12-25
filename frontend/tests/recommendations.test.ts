import { describe, expect, it } from "vitest";
import { shouldFoldRecommendations } from "../src/lib/recommendations";

const decide = (...queries: string[]) => shouldFoldRecommendations(
  queries.map(content => ({role: "user", content})), [],
);

describe("选定后收起商品", () => {
  it.each(["就这款", "好的，就买第一款吧", "我选第二个，多久能到？", "就要这个了", "帮我下单", "不需要再推荐了"])("%s 后询价不展开", text => {
    expect(decide("推荐耳机", text, "运费多少？")).toBe(true);
  });
  it.each(["就这一款吗？", "我还没选好", "不要这款", "比较一下第一款和第二款", "如果我选第一款呢？"])("%s 不算选定", text => {
    expect(decide(text)).toBe(false);
  });
  it("只依据用户意图，明确换一批后恢复", () => {
    expect(shouldFoldRecommendations([{role:"assistant", content:"就这款"}], [])).toBe(false);
    expect(decide("就这款", "不要再推荐", "换一批", "便宜一点")).toBe(false);
    expect(decide("就这款", "还有别的推荐吗？")).toBe(false);
    expect(decide("就这款", "帮我找一个背包")).toBe(false);
  });
  it("只收起本次购买确认，不把旧订单当成永久开关", () => {
    const pending = {action:"create", status:"pending", expired:false, expires_at:"2099-01-01"} as const;
    expect(shouldFoldRecommendations([], [pending])).toBe(true);
    expect(shouldFoldRecommendations([], [{...pending, status:"approved"}])).toBe(true);
    expect(shouldFoldRecommendations([], [{...pending, status:"rejected"}])).toBe(false);
    expect(shouldFoldRecommendations([], [{...pending, expired:true}])).toBe(false);
    expect(shouldFoldRecommendations([], [{...pending, action:"cancel"}])).toBe(false);
    const history = [{role:"user", content:"换一批"}] as const;
    const approved = {...pending, status:"approved"} as const;
    expect(shouldFoldRecommendations(history, [approved])).toBe(true);
    expect(shouldFoldRecommendations(history, [approved], true)).toBe(false);
    expect(shouldFoldRecommendations([...history, {role:"user",content:"就这款"}], [approved], true)).toBe(true);
  });
});
