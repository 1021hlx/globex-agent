import { useEffect, useState } from 'react';
import type { WorkspaceRequest } from './BuyerWorkspace';

type Tool = { name: string; description?: string; inputSchema: Record<string, unknown> };
type Call = { tool: string; status: string; elapsed_ms: number; created_at: string; origin: string };
const callLabels: Record<string, string> = { success: '成功', tool_error: '工具返回错误', denied: '授权失效', invalid: '参数错误', timeout: '超时', failed: '调用失败', cancelled: '已取消', drift: '目录变化' };
type Binding = { revision: number; catalog_hash: string; credential_configured: boolean; status: string; tools: Tool[]; approved: string[]; permitted_tools?: string[] };
function effectiveTools(binding: Binding) {
  // 兼容旧版授权响应未返回策略字段的情况，网关在执行时仍会复核。
  return binding.approved.filter(name => binding.permitted_tools?.includes(name) ?? true);
}

export default function ExtensionConnectorPanel({ request, id, revision, component = 'main', busy = false }: { request: WorkspaceRequest; id: string; revision: number; component?: string; busy?: boolean }) {
  const [binding, setBinding] = useState<Binding | null>(null), [token, setToken] = useState('');
  const [chosen, setChosen] = useState<string[]>([]), [tool, setTool] = useState(''), [input, setInput] = useState('{}');
  const [working, setWorking] = useState(false), [error, setError] = useState(''), [result, setResult] = useState('');
  const [calls, setCalls] = useState<Call[]>([]);
  const [refresh, setRefresh] = useState(0);
  const [historyError, setHistoryError] = useState(false);
  const available = binding ? effectiveTools(binding) : [];
  const body = { expected_revision: revision, component };
  useEffect(() => {
    let active = true;
    setCalls([]); setHistoryError(false);
    void request(`/extensions/${id}/connector/calls`, 'POST', { expected_revision: revision, component })
      .then(data => { if (active) setCalls((data.calls ?? []) as Call[]); })
      .catch(() => { if (active) setHistoryError(true); });
    return () => { active = false; };
  }, [request, id, revision, component, refresh]);
  useEffect(() => { let active = true; setBinding(null); setResult(''); setToken('');
    void request(`/extensions/${id}/connector/bind`, 'POST', body).then(data => { if (active) { setBinding(data as Binding); setChosen(effectiveTools(data as Binding)); setTool(''); setInput('{}'); setResult(''); } }).catch(e => { if (active) setError(String(e.message)); });
    return () => { active = false; };
  }, [request, id, revision, component]);
  const action = async (name: string, extra: Record<string, unknown> = {}) => {
    if (working || busy) return; setWorking(true); setError(''); setResult('');
    try { const data = await request(`/extensions/${id}/connector/${name}`, 'POST', { ...body, ...extra });
      if (name === 'try') setResult(JSON.stringify(data, null, 2));
      else { setBinding(data as Binding); setChosen(effectiveTools(data as Binding)); setTool(''); setInput('{}'); setResult(''); }
      if (name === 'bind') setToken('');
    } catch (e) { setError(e instanceof Error ? e.message : '连接失败，请重试'); } finally { if (name === 'try') setRefresh(n => n + 1); setWorking(false); }
  };
  return <section className="extension-connection" aria-label="MCP 连接与授权">
    <h3>MCP 连接与授权 <small>{binding?.status === 'connected' ? '已连接' : '待检查'}</small></h3>
    <details className="extension-credential"><summary>访问令牌 · {binding?.credential_configured ? '已配置' : '可选'}</summary><label>访问令牌 <small>{binding?.credential_configured ? '已加密保存，留空不修改' : '公开服务无需填写'}</small><div className="extension-inline"><input type="password" autoComplete="new-password" aria-label="MCP 访问令牌" value={token} onChange={e => setToken(e.target.value)} maxLength={8192} /><button disabled={working || busy || !token} onClick={() => void action('bind', { token })}>保存令牌</button>{binding?.credential_configured && <button disabled={working || busy} onClick={() => void action('bind', { token: '' })}>移除令牌</button>}</div></label></details>
    <button disabled={working || busy} onClick={() => void action('check')}>{working ? '处理中…' : '检查连通性并读取工具'}</button>
    {binding?.tools?.length ? <details className="extension-disclosure"><summary>可用工具<span>{available.length} / {binding.tools.length} 已授权</span></summary><div className="extension-tool-catalog">{binding.tools.map(t => <label key={t.name}><input type="checkbox" checked={chosen.includes(t.name)} disabled={working || busy || !binding.permitted_tools?.includes(t.name)} onChange={e => setChosen(e.target.checked ? [...chosen, t.name] : chosen.filter(n => n !== t.name))} /><span><strong>{t.name}</strong><small>{t.description?.slice(0, 180)}</small>{!binding.permitted_tools?.includes(t.name) && <small>未列入平台只读策略</small>}</span></label>)}</div><button disabled={working || busy || !chosen.length} onClick={() => void action('authorize', { binding_revision: binding.revision, catalog_hash: binding.catalog_hash, tools: chosen })}>授权选中的工具</button></details> : null}
    {binding && !!available.length && <details><summary>试用已授权工具</summary><label>工具<select aria-label="MCP 试用工具" value={tool} onChange={e => { setTool(e.target.value); setResult(''); }}><option value="">请选择</option>{available.map(name => <option key={name}>{name}</option>)}</select></label>{tool && <details><summary>参数格式</summary><pre>{JSON.stringify(binding.tools.find(t => t.name === tool)?.inputSchema, null, 2)}</pre></details>}<label>参数 JSON<textarea rows={3} value={input} onChange={e => setInput(e.target.value)} maxLength={16000} /></label><button disabled={!available.includes(tool) || working || busy} onClick={() => { try { const args: unknown = JSON.parse(input); if (!args || Array.isArray(args) || typeof args !== 'object') throw new Error('参数需要 JSON 对象'); void action('try', { tool, arguments: args }); } catch { setError('参数需要有效的 JSON 对象'); } }}>运行工具</button>{result && <pre className="extension-script-result">{result}</pre>}</details>}
    <details className="extension-disclosure">
      <summary>最近调用<span>{calls.length} 条</span></summary>
      <button disabled={working || busy} onClick={() => setRefresh(n => n + 1)}>刷新记录</button>
      {historyError ? <p role="alert">调用记录暂不可用</p> : !calls.length ? <p>暂无调用记录</p> :
        <ol className="extension-call-list">{calls.map((call, index) => <li key={index}>
          <strong>{call.tool || '未授权工具'}</strong> · {callLabels[call.status] ?? '未知'} · {call.elapsed_ms} ms
          <small>{call.origin === 'agent' ? '智能体' : '试用'} · {new Date(call.created_at).toLocaleString()}</small>
        </li>)}</ol>}
      <p className="extensions-help">最多显示最近 20 条。记录不包含参数、返回正文或令牌。</p>
    </details>
    {error && <p role="alert" className="extensions-error">{error}</p>}
  </section>;
}
