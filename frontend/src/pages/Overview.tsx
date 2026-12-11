import {useContext,useState} from 'react';
import {World,useApi,useRead,label,type Target} from '../client';
import {Button,Field,Pick,Empty,Notice} from '../components/ui';
import Chart from '../components/Chart';
import {durationText} from '../components/runText';
const scopeName:Record<string,string>={'xiyue.business':'真实 · 完整业务','xiyue.model':'真实 · 独立模型',mock:'模拟评测',unverified:'未核实'};
const pct=(v:number|null)=>v==null?'无数据':(100*v).toFixed(1)+'%';
export default function Overview(){
 const {go}=useContext(World),api=useApi(),[scope,S]=useState(''),[days,D]=useState('30'),[target,T]=useState('');
 const targets=useRead<Target[]>('targets',()=>api('/targets'),[]),params=new URLSearchParams({scope,days,target_id:target}).toString(),q=useRead(params,()=>api('/overview?'+params),null),d=q.data?.dashboard;
 const taskTable=(rows:any[])=>rows.length?<table className="ctable"><thead><tr><th>任务</th><th>目标</th><th>进度</th><th>状态</th><th>操作</th></tr></thead><tbody>{rows.map(r=><tr key={r.id}><td className="ux-wrap">{r.name}</td><td>{r.target}</td><td>{r.progress.executed} / {r.progress.planned}</td><td>{label(r.lifecycle)}</td><td><Button onClick={()=>go('tasks/'+r.id)}>查看任务</Button></td></tr>)}</tbody></table>:<Empty>此范围内暂无任务</Empty>;
 return <><div className="ux-overview-filters"><Field title="统计来源"><select aria-label="统计来源" value={scope||d?.scope||'xiyue.business'} onChange={e=>{S(e.target.value);T('')}}>{Object.entries(scopeName).map(([v,n])=><option key={v} value={v}>{n}</option>)}</select></Field><Field title="时间范围"><select aria-label="时间范围" value={days} onChange={e=>D(e.target.value)}>{[['7','近7天'],['30','近30天'],['90','近90天'],['0','全部时间']].map(([v,n])=><option key={v} value={v}>{n}</option>)}</select></Field><Pick title="评测对象" empty="全部对象" list={targets.data.filter(t=>(scope||d?.scope)==='mock'?t.adapter.startsWith('mock.'):t.adapter===(scope||d?.scope))} value={target} onChange={T}/><Button onClick={()=>go('connections')}>选择评测对象</Button></div><Notice text={q.error||targets.error}/>
 {!d?<p role="status">正在读取统计…</p>:<><div className="numbers ux-kpis">{[['评测用例',d.published_cases],['有效通过率',pct(d.quality.pass_rate)],['有效覆盖率',pct(d.quality.coverage)],['待解决失败案例',d.unresolved],['平均响应耗时',d.mean_response_ms==null?'无数据':durationText(d.mean_response_ms)],['当前任务',d.active_count]].map(([k,v])=><div key={k}><small>{k}</small><strong>{v}</strong></div>)}</div>
 <p className="muted">用例数为项目最新版本总数；其余按当前范围统计。通过率分母为有效评分，覆盖率分母为计划用例；耗时来自 {d.response_samples} 个成功回合。</p>
 <section><h2>评测趋势 · {scopeName[d.scope]||d.scope}</h2>{d.trend.length?<Chart label="当前范围真实记录的通过率与覆盖率趋势" option={{tooltip:{trigger:'axis'},legend:{data:['有效通过率','有效覆盖率']},grid:{left:55,right:24,top:48,bottom:35},xAxis:{type:'category',data:d.trend.map((v:any)=>v.day)},yAxis:{type:'value',name:'%',max:100},series:['pass_rate','coverage'].map((k,i)=>({name:i?'有效覆盖率':'有效通过率',type:'line',connectNulls:false,data:d.trend.map((v:any)=>v[k]==null?null:Number((v[k]*100).toFixed(2)))}))}}/>:<Empty>此范围没有已完成的评测数据</Empty>}</section>
 <section><h2>执行中与排队任务</h2>{taskTable(d.active)}</section><section><div className="section-title"><h2>最近完成</h2><Button onClick={()=>go('tasks')}>全部任务</Button></div>{taskTable(d.recent)}</section></>}
 </>}
