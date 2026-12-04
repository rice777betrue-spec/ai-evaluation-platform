import type {CaseSpec,Item} from '../client';
import {Field} from './ui';
export default function CaseSpecEditor({value,metrics,onChange}:{value?:CaseSpec|null,metrics:Item[],onChange:(spec:CaseSpec)=>void}){
 const v=value||{},ids=v.metric_version_ids||[],update=(patch:CaseSpec)=>onChange({...v,...patch});
 return <details><summary>用例适配与初始条件</summary><Field title="适用入口"><select aria-label="适用入口" value={v.entry||'any'} onChange={e=>update({entry:e.target.value})}><option value="any">不限</option><option value="model">直接模型</option><option value="business">业务文本</option><option value="agent">Agent</option></select></Field>
 <Field title="自由标签（用逗号分隔）"><input value={(v.tags||[]).join('，')} onChange={e=>update({tags:e.target.value.split(/[,，]/)})} onBlur={()=>update({tags:[...new Set((v.tags||[]).map(t=>t.trim()).filter(Boolean))]})}/></Field>
 <Field title="初始状态声明"><textarea maxLength={2000} value={v.initial_state||''} onChange={e=>update({initial_state:e.target.value})}/></Field><p className="muted">记录测试前提，不会据此修改业务环境，也不是重置成功的证据。</p><fieldset><legend>用例要求的指标版本</legend>{[...metrics,...ids.filter(id=>!metrics.some(m=>m.id===id)).map(id=>({id,name:'待替换的指标：'+id}))].map(m=><label key={m.id} className="check"><input type="checkbox" checked={ids.includes(m.id)} onChange={e=>update({metric_version_ids:e.target.checked?[...ids,m.id]:ids.filter(id=>id!==m.id)})}/>{m.name}</label>)}{!metrics.length&&!ids.length&&<p>尚无已发布指标。</p>}</fieldset></details>
}
