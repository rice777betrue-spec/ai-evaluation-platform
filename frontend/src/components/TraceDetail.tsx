import {useState} from 'react';
import {useApi,useRead,label} from '../client';
import {Button,Json,Empty,Notice} from './ui';
import Overlay from './Overlay';
import RuntimeStats from './RuntimeStats';
import {ScoreList} from './ScoreList';
import {durationText as ms,evidenceText} from './runText';
import {sourceText} from './Simulation';
import FailureCapture from './FailureCapture';

const stamp=(v:string)=>Date.parse(v)+Number('0.'+(v?.match(/\.(\d+)/)?.[1]?.slice(3)||'0'));
const pretty=(v:unknown)=>v==null?'未采集':typeof v==='string'?v:JSON.stringify(v,null,2);
function treeOrder(nodes:any[]){
 const byId=new Set(nodes.map(s=>s.span_id)),seen=new Set(),result:any[]=[];
 const ordered=[...nodes].sort((a,b)=>{const x=stamp(a.started_at),y=stamp(b.started_at);return Number.isFinite(x)&&Number.isFinite(y)?x-y:0});
 function visit(s:any){if(seen.has(s.span_id))return;seen.add(s.span_id);result.push(s);ordered.filter(c=>c.parent_id===s.span_id).forEach(visit)}
 ordered.filter(s=>!s.parent_id||!byId.has(s.parent_id)).forEach(visit);ordered.forEach(visit);return result;
}
export function TraceDetail({id}:{id:string}) {
 const api=useApi(),q=useRead(id,()=>api('/trace-turns/'+id),null),[node,N]=useState(''),d=q.data;
 if(!d)return <Notice text={q.error||'正在读取本轮证据…'}/>;
 const spans:any[]=treeOrder(d.spans||[]),active=spans.find(s=>s.span_id===node)||spans[0];
 const timed=spans.filter(s=>Number.isFinite(stamp(s.started_at))),start=Math.min(...timed.map(s=>stamp(s.started_at))),end=Math.max(...timed.map(s=>stamp(s.started_at)+(s.duration_ms??0)));
 const depth=(s:any)=>{let n=0,p=s.parent_id;const seen=new Set([s.span_id]);while(p&&!seen.has(p)&&n<12){seen.add(p);const parent=spans.find(x=>x.span_id===p);if(!parent)break;n++;p=parent.parent_id}return n};
 return <div className="trace-detail">
  <div className="section-title"><div><strong>{sourceText(d.source)} · {label(d.execution)}</strong><p className="muted">本轮总耗时 {ms(d.duration_ms)} · {evidenceText(d.evidence)}</p></div><FailureCapture resultId={d.case_result_id} assessment={d.assessment} execution={d.execution} terminal={['completed','failed','stopped','interrupted'].includes(d.lifecycle)}/></div>
  <details><summary>本轮输入与回复</summary><div className="columns"><pre>{pretty(d.input)}</pre><pre>{pretty(d.output)}</pre></div>{d.error&&<Json data={d.error}/>}</details>
  <RuntimeStats spans={spans} turn={d}/>
  <h3>Waterfall · 实测时间轴</h3>
  {!spans.length?<Empty>未采集节点，不能据此推断未执行。</Empty>:<div className="ux-waterfall">{spans.map(s=><button key={s.span_id} className={'ux-span-row '+(active?.span_id===s.span_id?'selected':'')} onClick={()=>N(s.span_id)} aria-pressed={active?.span_id===s.span_id}>
   <span style={{paddingLeft:depth(s)*12}}>{s.name}<small>{label(s.state)} · {evidenceText(s.evidence)}</small></span>
   <span className="ux-timeline">{timed.includes(s)?<i className={s.duration_ms==null?'point':''} style={{left:`${100*(stamp(s.started_at)-start)/(end-start||1)}%`,width:s.duration_ms==null?undefined:`${Math.max(.3,100*s.duration_ms/(end-start||1))}%`}}/>:<small>未采集起点</small>}</span><span>{ms(s.duration_ms)}</span>
  </button>)}</div>}
  <p className="muted">时间点仅代表已观测事件；未提供区间耗时不记为 0。节点可能重叠，不能相加当作总耗时。</p>
  {active&&<div className="ux-node"><h3>节点详情 · {active.name}</h3><p>{label(active.state)} · {ms(active.duration_ms)}</p><div className="columns"><div><small>输入</small><pre>{pretty(active.detail?.input)}</pre></div><div><small>输出</small><pre>{pretty(active.detail?.output)}</pre></div></div><details><summary>异常及原始证据</summary><Json data={active}/></details></div>}
  <h3>评分依据</h3><ScoreList scores={d.scores||[]}/>
  <details><summary>实际版本与本轮运行信息</summary><Json data={{target:d.target,session:d.session,run_id:d.run_id,extensions:d.extensions}}/></details>
 </div>
}
export default function TraceDrawer({id,onClose}:{id:string,onClose:()=>void}) {return <Overlay title="本轮调用链" drawer onClose={onClose}><TraceDetail key={id} id={id}/></Overlay>}
