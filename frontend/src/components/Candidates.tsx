import {useState} from 'react';
import {useApi,useAction} from '../client';
import {Button, Field, Notice} from './ui';
import type {DraftCase} from './CaseExchange';
export function Candidates({append}:{append:(items:DraftCase[])=>void}){
 const api=useApi(),act=useAction(),[kind,K]=useState('模型能力'),[count,C]=useState(2),[items,I]=useState<DraftCase[]>([]),[selected,S]=useState<number[]>([]);
 return <details><summary>AI 生成候选</summary><p>只发送类别与数量到本项目单独授权的本机生成模型，不发送已有数据，不借用裁判授权。</p><Field title="生成类别"><select aria-label="生成类别" value={kind} onChange={e=>K(e.target.value)}>{['业务路由','模型能力','Prompt 效果','记忆能力','多轮对话'].map(k=><option key={k}>{k}</option>)}</select></Field><Field title="生成数量"><input type="number" min={1} max={10} value={count} onChange={e=>C(Number(e.target.value))}/></Field><Button disabled={act.busy||!Number.isInteger(count)||count<1||count>10} onClick={()=>act.act(async()=>{I([]);S([]);const r=await api('/dataset-candidates',{category:kind,count});I(r.cases)},'请审核并选择要加入草稿的候选。')}>生成候选</Button><Notice text={act.message}/>{items.map((c,i)=><label className="check" key={i}><input type="checkbox" checked={selected.includes(i)} onChange={e=>S(e.target.checked?[...selected,i]:selected.filter(k=>k!==i))}/>{c.name} · {c.turns.join(' → ')} · 参考：{c.references?.join(' → ')||'无'}</label>)}{!!items.length&&<Button disabled={!selected.length} onClick={()=>append(items.filter((_,i)=>selected.includes(i)))}>加入待发布草稿</Button>}</details>
}
