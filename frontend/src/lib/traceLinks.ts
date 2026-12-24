// 只存本标签页里新对话的精确响应标识。恢复事件流的 GET 不能覆盖原始 POST。
export const validTrace = (id: unknown): id is string =>
  typeof id === "string" && /^(?!0{32})[a-f0-9]{32}$/.test(id);

export function rememberTrace(run: string, id: unknown) {
  if (!validTrace(id)) return;
  try { sessionStorage.setItem("globex.trace." + run, id); } catch { /* 禁用存储时仍可按日期查询 */ }
}

export function traceForRun(run?: string) {
  if (!run) return;
  try {
    const id = sessionStorage.getItem("globex.trace." + run);
    if (validTrace(id)) return id;
  } catch { /* 存储不可用 */ }
}
