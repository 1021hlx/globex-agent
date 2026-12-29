"""按买家和来源规格持久化一次性到价事件。"""
from contextlib import closing
from pathlib import Path
import sqlite3
import time
from uuid import uuid4


class PriceAlerts:
    def __init__(self, path: Path):
        self.path = path
        with closing(self.connect()) as db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS price_alerts (
                id TEXT PRIMARY KEY, buyer_id TEXT NOT NULL, product_id TEXT NOT NULL, sku_id TEXT NOT NULL,
                title TEXT NOT NULL, spec TEXT NOT NULL, currency TEXT NOT NULL, target_minor INTEGER NOT NULL,
                created_at INTEGER NOT NULL, reached_at INTEGER, reached_minor INTEGER,
                UNIQUE(buyer_id, product_id, sku_id));
              CREATE INDEX IF NOT EXISTS active_alerts ON price_alerts(reached_at, buyer_id);
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=8)
        db.row_factory = sqlite3.Row
        return db

    def items(self, buyer=None):
        with closing(self.connect()) as db:
            if buyer is None:
                rows = db.execute("SELECT * FROM price_alerts WHERE reached_at IS NULL")
            else:
                rows = db.execute("""SELECT * FROM price_alerts WHERE buyer_id=?
                    ORDER BY reached_at DESC, created_at DESC""", (buyer,))
            return [dict(row) for row in rows]

    def save(self, buyer, product, sku, currency, target, price):
        now = int(time.time())
        with closing(self.connect()) as db, db:
            # 重复提交同一目标保留首次达标记录，修改目标则生成新的监测编号。
            db.execute("""INSERT INTO price_alerts VALUES (?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(buyer_id, product_id, sku_id) DO UPDATE SET
                    id=excluded.id, currency=excluded.currency, target_minor=excluded.target_minor,
                    title=excluded.title, spec=excluded.spec, created_at=excluded.created_at,
                    reached_at=excluded.reached_at, reached_minor=excluded.reached_minor
                WHERE target_minor!=excluded.target_minor OR currency!=excluded.currency OR spec!=excluded.spec""",
                (uuid4().hex, buyer, product.product_id, sku.sku_id, product.title, sku.spec, currency,
                 target, now, now if price <= target else None, price if price <= target else None))
            if price <= target:
                db.execute("""UPDATE price_alerts SET reached_at=?, reached_minor=?
                    WHERE buyer_id=? AND product_id=? AND sku_id=? AND reached_at IS NULL""",
                    (now, price, buyer, product.product_id, sku.sku_id))

    def mark(self, events):
        with closing(self.connect()) as db, db:
            db.executemany("""UPDATE price_alerts SET reached_at=?, reached_minor=?
                WHERE id=? AND reached_at IS NULL""", [(int(time.time()), price, key) for key, price in events])

    def delete(self, buyer, key):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM price_alerts WHERE id=? AND buyer_id=?", (key, buyer))
