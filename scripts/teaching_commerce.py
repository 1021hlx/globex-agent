"""本机 Commerce 进程的只读查询扩展。继续使用公共服务的身份校验、报价和订单实现。"""
from datetime import datetime, timezone

from commerce.api import create_app
from commerce.domain.order.buyer import text

# 保留同来源多行，交由公共报价逻辑识别冲突。商品详情仍按租户、商家读取。
LOOKUP = """SELECT id FROM merchant_products WHERE tenant_id=?
            AND json_extract(data_json,'$.merchantId')=?
            AND json_extract(data_json,'$.sourceId')=?
            AND json_extract(data_json,'$.sourceSkuId')=? LIMIT 2"""


class _OfferView:
    def __init__(self, repo, keys):
        self.repo = repo
        self.keys = keys

    def __getattr__(self, name):
        return getattr(self.repo, name)

    def all(self, kind):
        if kind != "products":
            return self.repo.all(kind)
        return [self.repo.get("products", row[0]) for pid, sku in self.keys
                for row in self.repo.conn.execute(LOOKUP, (self.repo.tenant_id, self.repo.merchant_id, pid, sku))]


def build_app(settings=None):
    app = create_app(settings)
    buyer = app.state.buyer
    with buyer.db.transaction(buyer.tenant_id) as repo:
        repo.conn.execute("""CREATE INDEX IF NOT EXISTS globex_source_offer ON merchant_products(
            tenant_id,json_extract(data_json,'$.merchantId'),json_extract(data_json,'$.sourceId'),
            json_extract(data_json,'$.sourceSkuId'))""")
        repo.conn.execute("""CREATE INDEX IF NOT EXISTS globex_pending_session ON buyer_confirmations(
            tenant_id,buyer_id,session_id,status,expires_at)""")

    # 仅扩展本次工厂创建的实例，不改变包的类、商家入口或写事务。
    original = buyer.rpc
    def read_or_delegate(op, buyer_id, session_id, params):
        if op not in ("offers", "has_pending_confirmation"):
            return original(op, buyer_id, session_id, params)
        buyer_id = text(buyer_id, "买家身份")
        with buyer.db.snapshot(buyer.tenant_id, "buyer-gateway") as repo:
            if op == "has_pending_confirmation":
                session_id = text(session_id, "会话标识")
                rows = repo.conn.execute("""SELECT expires_at FROM buyer_confirmations
                    WHERE tenant_id=? AND buyer_id=? AND session_id=? AND status='pending'""",
                    (repo.tenant_id, buyer_id, session_id))
                now = datetime.now(timezone.utc)
                return {"pending": any(datetime.fromisoformat(row[0]) >= now for row in rows)}
            items = params.get("items", [])
            keys = {}
            if isinstance(items, list) and len(items) <= 200:
                for item in items:
                    if isinstance(item, dict):
                        keys[text(item.get("product_id"), "来源商品标识"), text(item.get("sku_id"), "来源规格标识")] = None
            return {"items": buyer.offers(_OfferView(repo, keys), items)}

    buyer.rpc = read_or_delegate
    return app
