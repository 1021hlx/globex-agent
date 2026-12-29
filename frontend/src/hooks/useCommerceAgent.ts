import { useEffect, useState, useSyncExternalStore } from "react";
import { CommerceClient } from "../lib/commerceClient";

export function useCommerceAgent(accountId?: string, checkAccount?: () => void) {
  const [client] = useState(() => {
    let storage: Storage | undefined;
    try {
      storage = window.localStorage;
    } catch {
      /* 存储受限时使用内存。 */
    }
    const base = (import.meta.env.VITE_API_BASE ?? "").replace(/\/$/, "");
    if (accountId) {
      // 登录用户从服务端恢复，不在教学用户的浏览器缓存中保存账号历史。
      return new CommerceClient({
        url: `${base}/commerce/ag-ui/run`, buyerId: accountId,
        fetch: async (input, init) => {
          const headers = new Headers(init?.headers);
          headers.set("X-Globex-Account", "1");
          const response = await fetch(input, { ...init, headers, credentials: "include" });
          if (response.status === 401 || response.status === 403) checkAccount?.();
          return response;
        },
      });
    }
    let accessToken = import.meta.env.VITE_API_TOKEN;
    try { accessToken ||= storage?.getItem("globex.access-token"); } catch { /* 可使用构建配置。 */ }
    return new CommerceClient({ url: `${base}/commerce/ag-ui/run`, storage,
      buyerId: import.meta.env.VITE_BUYER_ID || "pao-coder", accessToken });
  });
  const snapshot = useSyncExternalStore(client.subscribe, client.getSnapshot);
  useEffect(() => { void client.initialize(); return () => client.detach(); }, [client]);
  useEffect(() => {
    if (!accountId) return;
    const sync = () => {
      if (document.visibilityState === "visible" && client.getSnapshot().status !== "running")
        void client.refreshHistory();
    };
    const timer = window.setInterval(sync, 30000);
    window.addEventListener("focus", sync);
    document.addEventListener("visibilitychange", sync);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", sync);
      document.removeEventListener("visibilitychange", sync);
    };
  }, [client, accountId]);
  useEffect(() => {
    void client.refreshConfirmations();
    void client.refreshSkills();
  }, [client, snapshot.sessionId]);
  return {
    ...snapshot,
    submit: client.submit,
    uploadImage: client.uploadImage,
    loadImage: client.loadImage,
    deleteImage: client.deleteImage,
    submitForm: client.submitForm,
    resolveToolApproval: client.resolveToolApproval,
    stop: client.stop,
    reset: client.reset,
    setSession: client.setSession,
    renameSession: client.renameSession,
    deleteSession: client.deleteSession,
    prepareOrder: client.prepareOrder,
    prepareCancel: client.prepareCancel,
    resolveConfirmation: client.resolveConfirmation,
    refreshConfirmations: client.refreshConfirmations,
    refreshSkills: client.refreshSkills,
    refreshHistory: client.refreshHistory,
    loadOlder: client.loadOlder,
    workspaceRequest: client.workspaceRequest,
    speechSocketUrl: client.speechSocketUrl,
    resume: client.resume,
  };
}
