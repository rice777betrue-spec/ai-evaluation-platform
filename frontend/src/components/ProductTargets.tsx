import {useContext,useState} from 'react';
import {World,useApi,useAction,useRead,type Target} from '../client';
import {Button,Field,Notice} from './ui';

import {reviewUI, ReviewConnection} from './HistoryReview';

type Binding={id:string,name:string,adapter:string,environment:string,revision:string,expected_manifest_id:string};
export default function ProductTargets({targets,onChange}:{targets:Target[],onChange:()=>void}){
 const {project,go}=useContext(World),api=useApi(),action=useAction();
 const catalog=useRead<Binding[]>(project?.id||'',()=>api('/xiyue-bindings'),[]);
 const [choice,choose]=useState(''),[verified,show]=useState<{id:string,model:string,version:string}|null>(null);
 const available=catalog.data.filter(b=>!targets.some(t=>t.id===b.id));
 const binding=available.find(b=>b.id===choice)??available[0];
 const live=targets.filter(t=>t.adapter.startsWith('xiyue.'));
 const mode=(k:string)=>k==='xiyue.business'?'完整业务':'独立模型';
 return <section aria-label="小夜灯真实产品"><h2>小夜灯真实产品</h2>{reviewUI&&<ReviewConnection targets={targets}/>}
 {catalog.loading?<p className="muted">正在读取本项目的授权绑定…</p>:!catalog.error&&!live.length&&!binding&&<p className="muted">尚未授权测试环境。请管理员为本项目配置独立测试板绑定；无需在网页填写地址或证书。</p>}
 {binding&&<div className="line"><Field title="已授权的测试环境"><select aria-label="已授权的测试环境" value={binding.id} onChange={e=>choose(e.target.value)}>{available.map(b=><option key={b.id} value={b.id}>{b.name} · {mode(b.adapter)} · {b.environment}</option>)}</select></Field>
 <Button disabled={action.busy||project?.archived} onClick={()=>action.act(async()=>{await api('/targets',{name:binding.name,adapter:binding.adapter,binding_id:binding.id});onChange()},'已核对连接和版本，并添加到本项目。未发送测试问题。')}>验证并接入</Button></div>}
 {live.map(t=><div className="row" key={t.id}><b>{t.name}</b><small>{mode(t.adapter)}</small><div className="actions actions-inline"><Button disabled={!!project?.archived} onClick={()=>go('bench/'+t.id)}>{reviewUI?'查看独立模型评测入口':'用此对象评测'}</Button><Button disabled={action.busy||reviewUI} title={reviewUI?'历史查阅不会连接设备':undefined} onClick={()=>action.act(async()=>{show(null);const h=await api(`/targets/${t.id}/health`);show({id:t.id,model:h.version.manifest.model_id,version:h.version.manifest.manifest_id})},'')}>检查连接与版本</Button></div></div>)}
 {verified&&<p role="status">{live.find(t=>t.id===verified.id)?.name}：连接已验证 · {verified.model} · {verified.version}</p>}<Notice text={catalog.error||action.message}/></section>
}
