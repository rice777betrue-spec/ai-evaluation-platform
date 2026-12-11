import {useEffect,useState} from 'react';
import {useApi,useAction,type Item} from '../client';
import {Field,Button,Notice} from './ui';
import CaseSpecEditor from './CaseSpecEditor';
export default function RegressionEditor({failure,metrics,onSaved,onDirty}:{failure:any,metrics:Item[],onSaved:()=>void,onDirty:(v:boolean)=>void}) {
 const api=useApi(),a=useAction(),source=failure.original.regression_plan||failure.original.case.plan;
 const [draft,D]=useState({name:source.name||'回归用例',turns:source.turns,references:source.references||source.turns.map(()=>null),category:source.category||null,spec:source.spec||null}),[changed,C]=useState(false);
 useEffect(()=>{onDirty(changed);return()=>onDirty(false)},[changed]);
 return <details open><summary>补充正确期望与回归标准</summary><p className="muted">原问题和前置对话保留，实际错误回答不作为参考答案。</p>{draft.turns.map((t:string,i:number)=><div key={i}><p>{i+1}. {t}</p><Field title={`第 ${i+1} 轮正确期望（可留空）`}><textarea rows={2} value={draft.references[i]||''} onChange={e=>{C(true);D({...draft,references:draft.turns.map((_:string,j:number)=>j===i?e.target.value||null:draft.references[j])})}}/></Field></div>)}<CaseSpecEditor value={draft.spec} metrics={metrics} onChange={spec=>{C(true);D({...draft,spec})}}/><div className="actions"><Button disabled={!changed||a.busy} onClick={()=>a.act(async()=>{await api(`/failures/${failure.id}/regression-plan`,draft,'PUT');C(false);onSaved()},'正确期望与回归标准已保存')}>保存回归用例草稿</Button></div><Notice text={a.message}/>{changed&&<p role="status">请先保存草稿，再加入回归集。</p>}</details>
}
