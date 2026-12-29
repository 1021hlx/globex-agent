import { useCallback, useEffect, useState, type FormEvent } from "react";
import App from "../App";
import "./account.css";

export type Account = { buyer_id: string; username: string; expires_at: number };
type Session = { enabled: boolean; required: boolean; account: Account | null };
const base = (import.meta.env.VITE_API_BASE ?? "").replace(/\/$/, "");

async function accountRequest(action: string, body?: object): Promise<Session> {
  const response = await fetch(`${base}/commerce/account/${action}`, {
    method: body ? "POST" : "GET", credentials: "include", cache: "no-store",
    headers: { "X-Globex-Account": "1", ...(body && { "Content-Type": "application/json" }) },
    body: body && JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw Error(typeof data.detail === "string" ? data.detail : "账号服务暂不可用");
  if (typeof data.enabled !== "boolean" || typeof data.required !== "boolean") throw Error("账号状态异常");
  return data;
}

export default function AccountGateway() {
  const [session, setSession] = useState<Session>();
  const [mode, setMode] = useState<"login" | "register" | null>(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [version, setVersion] = useState(0);
  const refresh = useCallback(() => setVersion(value => value + 1), []);
  const account = session?.account;

  useEffect(() => {
    let active = true;
    accountRequest("session").then(result => {
      if (active) {
        if (account && !result.account) setMode("login");
        setSession(result); setError("");
      }
    }).catch(() => {
      if (active) setError("无法读取登录状态，请检查连接。");
    });
    return () => { active = false; };
  }, [version]);

  useEffect(() => {
    const changed = (event: StorageEvent) => {
      if (event.key === "globex.account.changed") location.reload();
    };
    window.addEventListener("storage", changed);
    window.addEventListener("focus", refresh);
    const timer = account && window.setTimeout(() => {
      setSession(undefined);
      setMode("login");
      refresh();
    }, Math.max(0, account.expires_at * 1000 - Date.now()));
    return () => {
      window.removeEventListener("storage", changed);
      window.removeEventListener("focus", refresh);
      window.clearTimeout(timer ?? undefined);
    };
  }, [account?.expires_at, refresh]);

  async function change(action: string, body: object) {
    if (saving) return;
    setSaving(true);
    setError("");
    try {
      const next = await accountRequest(action, body);
      setSession(next);
      setMode(action === "logout" ? "login" : null);
      try { localStorage.setItem("globex.account.changed", crypto.randomUUID()); } catch { /* 焦点恢复时复查 */ }
      refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "请稍后重试");
    } finally { setSaving(false); }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void change(mode ?? "login", { username: form.get("username"), password: form.get("password") });
  }

  if (session && !mode && (account || !session.required)) {
    return <>
      <App key={account?.buyer_id ?? "guest"} account={account}
        accountAction={session.enabled ? () => account ? void change("logout", {}) : setMode("login") : undefined}
        checkAccount={refresh} />
      {error && <button className="account-error" onClick={refresh} role="alert">{error} · 重试</button>}
    </>;
  }
  const creating = mode === "register";
  return <main className="account-page">
    <section aria-label="Globex 账号">
      <strong>Globex 环球好物</strong>
      {!session ? <p role="status">{error || "正在读取账号…"} {error && <button onClick={refresh}>重试</button>}</p> :
        <form onSubmit={submit}>
          <h1>{creating ? "创建账号" : "登录账号"}</h1>
          <p>在连接同一服务的设备上继续选购，查看会话、收藏、偏好和降价提醒。</p>
          <label>用户名<input name="username" required autoComplete="username" minLength={3} maxLength={32}
            placeholder="3–32 位中文、字母、数字或下划线" /></label>
          <label>密码<input name="password" type="password" required minLength={10} maxLength={128}
            autoComplete={creating ? "new-password" : "current-password"} placeholder="至少 10 个字符" /></label>
          {error && <p role="alert">{error}</p>}
          <button className="account-primary" type="submit" disabled={saving}>{saving ? "正在处理…" : creating ? "注册并登录" : "登录"}</button>
          <div>
            <button type="button" disabled={saving} onClick={() => { setMode(creating ? "login" : "register"); setError(""); }}>
              {creating ? "已有账号，去登录" : "创建账号"}
            </button>
            {!session.required && <button type="button" disabled={saving} onClick={() => {setMode(null); setError("");}}>返回教学模式</button>}
          </div>
        </form>}
    </section>
  </main>;
}
