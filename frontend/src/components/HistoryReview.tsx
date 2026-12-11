import {useContext, useRef} from 'react';
import {World, request, useAction, useApi, useRead, type Target} from '../client';
import {Button, Notice} from './ui';

// Presentation only. Authority comes from the server-side inspection gate and project token.
export const reviewUI = import.meta.env.MODE === 'history-review';

export function ReviewLogin() {
  const {authorize} = useContext(World), action = useAction(), input = useRef<HTMLInputElement>(null);
  async function open(file: File) {
    if (file.name !== 'project-access.json' || file.size > 8192) throw Error('请选择管理员交付的 project-access.json（不是设备证书）。');
    let data;
    try { data = JSON.parse(await file.text()); } catch { throw Error('无法读取项目凭据文件。'); }
    // Never send the file, log it, or use its origin as a request destination.
    if (location.origin !== 'http://127.0.0.1:8126' || data?.origin !== location.origin ||
        !/^[a-f0-9]{32}$/.test(data?.project_id ?? '') || typeof data?.token !== 'string' ||
        !/^[A-Za-z0-9_-]{16,256}$/.test(data.token)) throw Error('凭据格式或所属中台地址不符，未发送令牌。');
    const projects = await request('/projects', data.token);
    const p = projects.find((p: {id: string}) => p.id === data.project_id);
    if (!p) throw Error('此令牌未获该项目授权。');
    await authorize({...p, token: data.token});
  }
  return <div><Button disabled={action.busy} onClick={()=>input.current?.click()}>从本机项目凭据文件授权</Button>
    <input ref={input} hidden type="file" accept=".json" aria-label="本机项目凭据文件" onChange={e=>{
      const file=e.currentTarget.files?.[0]; e.currentTarget.value=''; if(file) void action.act(()=>open(file),'项目已授权');
    }}/><p className="muted">选择 project-access.json。文件不会上传；项目令牌只在当前标签页使用。</p><Notice text={action.message}/></div>;
}

type Connection={base_url:string, authentication:string, environment:string, revision:string, adapter:string, run_id:string, device_enabled:boolean};
export function ReviewConnection({targets}:{targets:Target[]}) {
  const api=useApi(), {project,go}=useContext(World);
  const q=useRead<Connection|null>(project?.id||'',()=>api('/history-connection'),null);
  const d=q.data;
  return <>{q.error&&<Notice text={q.error}/>}{d&&<>
    <p>当前仅查阅历史；未连接设备，不进行在线探测。</p>
    <p><b>上次真机接入</b>　<code>{d.base_url}</code><br/>环境：{d.environment} · {d.adapter} · 修订 {d.revision}<br/>认证：{d.authentication} 双向证书。地址、证书及运行库白名单由管理员配置，网页不接收设备私钥。</p>
    {!targets.some(t=>t.adapter==='xiyue.business')&&<p>完整业务（xiyue.business）：本项目尚未登记，不能选作评测对象。</p>}
    <Button onClick={()=>go('report/'+d.run_id)}>查看上次独立模型报告</Button>
  </>}</>;
}

export function ReviewTurn({turn}:{turn:any}) {
  const x=turn.extensions?.xiyue;
  if(!x) return null;
  return <details><summary>会话、请求与运行编号</summary>
    <p>设备会话（第 {x.generation} 代）：<code>{x.session_id}</code><br/>设备请求：<code>{x.request_id}</code><br/>中台 Trace：<code>{turn.trace?.id ?? '未采集'}</code><br/>设备 Trace：<code>{turn.trace?.adapter_trace_id ?? '未采集'}</code><br/>设备执行耗时：{x.device_duration_ms == null ? '未采集' : `${x.device_duration_ms.toFixed(3)} ms`}</p>
  </details>;
}
