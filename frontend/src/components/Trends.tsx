import {useState} from 'react';
import {useApi,useRead} from '../client';
import {Pick,Notice,Empty} from './ui';
import Chart from './Chart';
export default function Trends(){
 const api=useApi(),[base,B]=useState(''),[metric,M]=useState('');
 const list=useRead<any[]>('experiments',()=>api('/experiments'),[]),trend=useRead<any[]>(base,()=>api('/overview/trend/'+base),[]),points=trend.data;
 const metrics=Object.entries(points.find(x=>x.id===base)?.metrics||{}).map(([id,v]:[string,any])=>({id,name:v.kind+' · '+id.slice(0,8)}));
 const series=(key:string)=>points.map(x=>x.reasons.length?null:key==='latency'?x.timing?.response.mean_ms??null:metric?(x.metrics[metric]?.valid?100*x.metrics[metric].passed/x.metrics[metric].valid:null):x.stats?.pass_rate==null?null:100*x.stats.pass_rate);
 return <section><h2>可比实验历史趋势</h2><div className="columns"><Pick title="趋势基线" list={list.data} value={base} onChange={v=>{B(v);M('')}}/><Pick title="趋势指标" empty="总体通过率" list={metrics} value={metric} onChange={M}/></div><Notice text={list.error||trend.error}/>{trend.loading?<p>正在核对可比性…</p>:!base?<Empty>选择基线后查看最近可比实验，缺失值不补零。</Empty>:<><Chart label="可比实验通过率及响应耗时趋势" option={{tooltip:{trigger:'axis'},legend:{data:['有效通过率','响应耗时']},grid:{left:55,right:65,top:50,bottom:65},xAxis:{type:'category',data:points.map(x=>x.name),axisLabel:{rotate:15}},yAxis:[{type:'value',name:'%',max:100},{type:'value',name:'ms'}],series:[{name:'有效通过率',type:'line',connectNulls:false,data:series('rate')},{name:'响应耗时',type:'line',yAxisIndex:1,connectNulls:false,data:series('latency')}]}}/><details><summary>趋势纳入与排除依据</summary>{points.map(x=><p key={x.id}>{x.name} · {x.created_at} · {x.reasons.length?'不纳入：'+x.reasons.join('；'):'控制条件可比（不表示因果关系）'}</p>)}</details></>}</section>
}
