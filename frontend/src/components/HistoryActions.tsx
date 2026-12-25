import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { SessionSummary } from "../types";
import Modal from "./Modal";
import Icon from "./Icon";
import "./historyActions.css";

type Props = {
  item: SessionSummary;
  disabled: boolean;
  onDialog: () => void;
  onRename: (id: string, title: string) => Promise<void>;
  onDelete: (id: string, automation?: { action: "pause" | "renew"; revision: number }) => Promise<void>;
};

export default function HistoryActions({ item, disabled, onDialog, onRename, onDelete }: Props) {
  const [menu, setMenu] = useState<"above" | "below" | "inline" | null>(null);
  const [dialog, setDialog] = useState<"rename" | "delete" | null>(null);
  const [title, setTitle] = useState("");
  const [pending, setPending] = useState(false);
  const [linked, setLinked] = useState<SessionSummary["linkedAutomation"]>();
  const [action, setAction] = useState<"pause" | "renew" | null>(null);
  const [error, setError] = useState("");
  const trigger = useRef<HTMLButtonElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const rename = dialog === "rename";
  const heading = rename ? "重命名会话" : "删除会话";

  useEffect(() => {
    if (!menu) return;
    const outside = (event: PointerEvent) => {
      if (!trigger.current?.parentElement?.contains(event.target as Node)) setMenu(null);
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [menu]);

  function openDialog(action: "rename" | "delete") {
    trigger.current?.focus();
    setMenu(null);
    setTitle(item.title);
    setLinked(action === "delete" ? item.linkedAutomation : undefined);
    setAction(null);
    setError("");
    onDialog();
    setDialog(action);
  }

  async function confirm() {
    if (pending || disabled || (rename && !title.trim()) || (linked && !action)) return;
    setPending(true);
    setError("");
    try {
      if (rename) await onRename(item.id, title.trim());
      else await onDelete(item.id, linked && action ? { action, revision: linked.revision } : undefined);
      setDialog(null);
    } catch (cause) {
      setError(cause instanceof Error && "status" in cause ? cause.message : "操作失败，请检查网络后重试。");
    } finally {
      setPending(false);
    }
  }

  return <div className="history-actions"
    onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setMenu(null); }}
    onKeyDown={event => {
      if (menu && event.key === "Escape") {
        event.stopPropagation();
        setMenu(null);
        trigger.current?.focus();
      }
    }}>
    <button ref={trigger} className="history-more" aria-label={`会话操作：${item.title}`}
      title="会话操作" aria-expanded={!!menu} disabled={disabled}
      onClick={event => {
        const button = event.currentTarget;
        const bounds = button.closest(".sidebar-history")!.getBoundingClientRect();
        const rect = button.getBoundingClientRect();
        if (menu) setMenu(null);
        else if (bounds.bottom - rect.bottom >= 88) setMenu("below");
        else if (rect.top - bounds.top >= 88) setMenu("above");
        else setMenu("inline");
      }}><Icon name="more" /></button>
    {menu && <div className={`history-options ${menu}`} role="group" aria-label="会话操作">
      <button disabled={disabled} onClick={() => openDialog("rename")}><Icon name="edit" />重命名</button>
      <button disabled={disabled} className="history-remove" onClick={() => openDialog("delete")}><Icon name="trash" />删除</button>
    </div>}
    {dialog && createPortal(<Modal title={heading} initialFocusRef={rename ? input : cancel}
      onClose={() => { if (!pending) setDialog(null); }}>
      <form className="history-dialog" onSubmit={event => { event.preventDefault(); void confirm(); }}>
        <h2>{heading}</h2>
        {rename ? <input ref={input} id="session-title" aria-label="会话名称" value={title}
          maxLength={80} disabled={pending} onFocus={event => event.target.select()}
          onChange={event => setTitle(event.target.value)} placeholder="输入会话名称" />
          : <p>确定删除「<strong>{item.title}</strong>」吗？该会话将从最近选购和搜索中移除，订单和收藏会保留。</p>}
        {linked && <fieldset disabled={pending}>
          <legend>关联自动化「{linked.name}」</legend>
          <label><input type="radio" name="task" checked={action === "pause"} onChange={() => setAction("pause")} />
            暂停任务，恢复后使用新会话</label>
          <label><input type="radio" name="task" checked={action === "renew"} onChange={() => setAction("renew")} />
            保持运行，下次使用新会话</label>
        </fieldset>}
        {error && <p role="alert">{error}</p>}
        <footer>
          <button type="button" ref={cancel} disabled={pending} onClick={() => setDialog(null)}>取消</button>
          <button type="submit" className={rename ? "history-save" : "history-delete"}
            disabled={pending || disabled || (rename && !title.trim()) || (!!linked && !action)}>
            {pending ? "处理中…" : rename ? "保存" : "确认删除"}
          </button>
        </footer>
      </form>
    </Modal>, document.body)}
  </div>;
}
