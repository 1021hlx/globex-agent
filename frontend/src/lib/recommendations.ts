import type { ChatMessage, TradeConfirmation } from "../types";

type OrderState = Pick<TradeConfirmation, "action" | "status" | "expired" | "expires_at">;

// 只决定商品区是否默认展开，绝不据此提交或确认交易。
const choice = /^(?:好的?|行|可以)?[，, ]*(?:那就|那)?(?:我)?(?:决定|确定|确认)?(?:就(?:选|买|要|定)?|选(?:择)?|买|要|定)(?:这|那|第[一二三四五六七八九十\d]+)(?:一)?(?:款|个|件|台|双|副|套|只)(?:吧|了)?(?:$|[，,。！!\s])/;
const checkout = /^(?:(?:请|直接|帮我|给我|确认|现在|可以|就|去|我要)\s*)*下单(?:吧|了)?(?:$|[，,。！!\s])/;
const stop = /(?:不要|不用|不需要|别)(?:再|继续)?推荐/;
const browse = /(?:换一批|换几款|重新选|再看看|看看其他|还有别的|其他推荐|(?:再|重新|继续|帮我|给我|请|想要|^)(?:找|搜|挑|推荐)|查找与所附图片相似)/;

export function recommendationIntent(text: string) {
  const query = text.trim();
  if (stop.test(query) || choice.test(query) || checkout.test(query)) return "fold";
  if (browse.test(query)) return "browse";
  return null;
}

export function shouldFoldRecommendations(
  messages: readonly Pick<ChatMessage, "role" | "content">[],
  confirmations: readonly OrderState[],
  requestedAfterOrder = false,
): boolean {
  // 确认单没有对应的消息序号，不能用历史里的“换一批”覆盖后来的下单操作。
  const hasOrder = confirmations.some(c => c.action === "create" && (
    c.status === "approved" || (c.status === "pending" && !c.expired && Date.parse(c.expires_at) > Date.now())
  ));
  if (hasOrder && !requestedAfterOrder) return true;
  for (let i = messages.length - 1; i >= 0; i--) {
    const message = messages[i];
    if (message.role !== "user") continue;
    const intent = recommendationIntent(message.content);
    if (intent) return intent === "fold";
  }
  return false;
}
