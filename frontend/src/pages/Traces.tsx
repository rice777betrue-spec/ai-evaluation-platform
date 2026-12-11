import {TraceDetail} from '../components/TraceDetail';
import './traces.css';
import {sourceText} from '../components/Simulation';
import {useContext,useState} from 'react';
import {World,label,useApi,useRead} from '../client';
import {Button,Notice,Empty,Field} from '../components/ui';
import {durationText as ms,evidenceText as evidenceLabel} from '../components/runText';
// Preserve microseconds from Python ISO timestamps; Date.parse alone truncates to ms.

type RequestRow = {
  id:string; trace_id:string|null; input:string|null; turn_id:number; target:string|null;
  duration_ms:number|null; execution:string; evidence:string; source:string;
};
const filterStates=['observed','unavailable','failed','succeeded','unknown','rejected'];
function RequestTable({rows,selected,open}:{rows:RequestRow[];selected:string;open:(id:string)=>void}) {
  return <table className="trace-table" aria-label="请求记录" role="table">
    <thead><tr>{['问题 / 请求 ID','被测对象','轮次','耗时','运行状态','操作'].map(h=><th scope="col" key={h}>{h}</th>)}</tr></thead>
    <tbody>{rows.map(row=><tr key={row.id} className={selected===row.id?'is-current':undefined}>
      <td className="trace-question"><span className="trace-ellipsis" title={row.input??undefined}>{row.input||'输入未采集'}</span><code title={row.trace_id||row.id}>{(row.trace_id||row.id).slice(0,10)}</code></td>
      <td className="trace-target"><span className="trace-cell-label" aria-hidden="true">被测对象</span><span className="trace-ellipsis" title={row.target??undefined}>{row.target||'未采集'}</span><small>{sourceText(row.source)}</small></td>
      <td className="trace-turn"><span className="trace-cell-label" aria-hidden="true">轮次</span>第 {row.turn_id} 轮</td>
      <td className="trace-time"><span className="trace-cell-label" aria-hidden="true">耗时</span>{ms(row.duration_ms)}</td>
      <td className="trace-state"><span className="trace-cell-label" aria-hidden="true">运行状态</span>{label(row.execution)}<small>{evidenceLabel(row.evidence)}</small></td>
      <td className="trace-action"><Button aria-current={selected===row.id?'true':undefined} onClick={()=>open(row.id)}>查看链路</Button></td>
    </tr>)}</tbody>
  </table>;
}
export default function Traces({id}:{id:string}){
 const api=useApi(),{go}=useContext(World),[q,Q]=useState(''),[state,S]=useState(''),[session,H]=useState(''),[offset,O]=useState(0),[experiment,X]=useState(''),[version,V]=useState(''),[day,Y]=useState(''),ex=useRead('experiments',()=>api('/experiments'),[]);
 const qs=new URLSearchParams({q,state,session,experiment,version,day,offset:String(offset)}).toString(), list=useRead(qs,()=>api('/trace-search?'+qs),[]),detail=useRead(id,()=>api('/trace-turns/'+id),null),d=detail.data;
 return <><p className="muted">按请求查阅真实采集记录；来源为 mock 的记录标为模拟数据。</p><Notice text={list.error||detail.error||ex.error}/><section className="trace-index"><h2>请求记录</h2>
   <div className="trace-filters" role="group" aria-label="筛选请求记录">
     <Field title="搜索"><input aria-label="搜索追踪" placeholder="问题、回复、对象或 ID" maxLength={150} value={q} onChange={e=>{Q(e.target.value);O(0)}}/></Field>
     <Field title="状态"><select aria-label="追踪状态" value={state} onChange={e=>{S(e.target.value);O(0)}}><option value="">全部状态</option>{filterStates.map(k=><option key={k} value={k}>{['observed','unavailable'].includes(k)?evidenceLabel(k):label(k)}</option>)}</select></Field>
     <Field title="关联实验"><select aria-label="筛选关联实验" value={experiment} onChange={e=>{X(e.target.value);O(0)}}><option value="">全部实验</option>{ex.data.map((e:any)=><option value={e.id} key={e.id}>{e.name}</option>)}</select></Field>
     <Field title="数据版本"><input aria-label="精确数据版本 ID" placeholder="数据版本 ID" maxLength={64} value={version} onChange={e=>{V(e.target.value);O(0)}}/></Field>
     <Field title="日期（UTC）"><input aria-label="追踪日期 UTC" type="date" value={day} onChange={e=>{Y(e.target.value);O(0)}}/></Field>
   </div>
   {session&&<Button onClick={()=>{H('');O(0)}}>清除会话筛选</Button>}
   {!!list.data.length&&<RequestTable rows={list.data} selected={id} open={tid=>go('traces/'+tid)}/>}
   {list.loading&&!list.data.length?<p>正在读取记录…</p>:!list.error&&!list.data.length&&<Empty>无匹配记录</Empty>}<div className="actions"><Button disabled={!offset} onClick={()=>O(offset-50)}>上一页</Button><Button disabled={list.data.length<50} onClick={()=>O(offset+50)}>下一页</Button></div></section>{d&&<section><h2>请求详情 · {sourceText(d.source)}</h2><div className="actions"><Button onClick={()=>{H(d.session);Q('');S('');O(0)}}>同一会话</Button><Button onClick={()=>go('tasks/'+d.run_id)}>关联任务</Button><Button onClick={()=>go('report/'+d.run_id)}>关联报告</Button></div><TraceDetail key={id} id={id}/></section>}</>}
