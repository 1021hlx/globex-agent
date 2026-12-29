"""本地账号及可逐设备撤销的会话。数据库只存加盐口令派生值和随机会话号的摘要。"""
from contextlib import closing
import hashlib
import hmac
from pathlib import Path
import re
import secrets
import sqlite3
import time
import unicodedata

SESSION_TTL = 12 * 3600
COOKIE = "globex_session"
ACCOUNT_PREFIX = "acct_"


class LoginLimited(ValueError):
    pass


def digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def password_hash(password, salt):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**15, r=8, p=3,
                          dklen=32, maxmem=64 * 1024 * 1024)


class LocalAccounts:
    def __init__(self, path: Path):
        self.path = path
        with closing(self.connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS accounts(
                    name_key TEXT PRIMARY KEY, username TEXT NOT NULL, buyer_id TEXT UNIQUE NOT NULL,
                    salt BLOB NOT NULL, password_hash BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS logins(
                    token_hash TEXT PRIMARY KEY, buyer_id TEXT NOT NULL, expires_at INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS login_expiry ON logins(expires_at);
                CREATE TABLE IF NOT EXISTS login_limits(
                    scope TEXT PRIMARY KEY, count INTEGER NOT NULL, reset_at INTEGER NOT NULL);
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=8)
        db.row_factory = sqlite3.Row
        return db

    def _limit(self, name, host, now):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM login_limits WHERE reset_at<=?", (now,))
            for key, maximum in (("name:"+name, 12), ("host:"+host, 100)):
                db.execute("""INSERT INTO login_limits VALUES (?,1,?)
                    ON CONFLICT(scope) DO UPDATE SET count=count+1""", (digest(key), now+300))
                if db.execute("SELECT count FROM login_limits WHERE scope=?", (digest(key),)).fetchone()[0] > maximum:
                    raise LoginLimited("尝试过于频繁，请稍后再试")

    def authenticate(self, username, password, host, *, create, previous):
        username = unicodedata.normalize("NFKC", username.strip())
        if not re.fullmatch(r"[a-zA-Z0-9_\u4e00-\u9fff]{3,32}", username):
            raise ValueError("用户名需为 3–32 位中文、字母、数字或下划线")
        if not 10 <= len(password) <= 128 or not password.strip():
            raise ValueError("密码需为 10–128 个字符")
        name = username.casefold()
        now = int(time.time())
        self._limit(name, host, now)
        with closing(self.connect()) as db, db:
            row = db.execute("SELECT * FROM accounts WHERE name_key=?", (name,)).fetchone()
            salt = row["salt"] if row else secrets.token_bytes(16)
            derived = password_hash(password, salt)
            if create:
                buyer = ACCOUNT_PREFIX + secrets.token_hex(16)
                try:
                    db.execute("INSERT INTO accounts VALUES (?,?,?,?,?)", (name, username, buyer, salt, derived))
                except sqlite3.IntegrityError:
                    raise ValueError("用户名已注册") from None
            else:
                if not row or not hmac.compare_digest(row["password_hash"], derived):
                    raise ValueError("用户名或密码错误")
                buyer = row["buyer_id"]
                username = row["username"]
            token = secrets.token_urlsafe(32)
            expires = now + SESSION_TTL
            db.execute("DELETE FROM logins WHERE expires_at<=? OR token_hash=?", (now, digest(previous)))
            db.execute("INSERT INTO logins VALUES (?,?,?)", (digest(token), buyer, expires))
            db.execute("DELETE FROM login_limits WHERE scope=?", (digest("name:"+name),))
            return token, {"buyer_id": buyer, "username": username, "expires_at": expires}

    def lookup(self, token):
        if not token:
            return None
        with closing(self.connect()) as db:
            row = db.execute("""SELECT buyer_id,username,expires_at FROM logins JOIN accounts USING(buyer_id)
                WHERE token_hash=? AND expires_at>?""", (digest(token), int(time.time()))).fetchone()
            return dict(row) if row else None

    def revoke(self, token):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM logins WHERE token_hash=?", (digest(token),))
