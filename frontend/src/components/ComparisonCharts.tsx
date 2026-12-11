import Chart from './Chart';
import {Empty} from './ui';
const percent=(v:number|null)=>v==null?null:Number((100*v).toFixed(2));
export default function ComparisonCharts({d,onMetric,onCategory}:{d:any,onMetric:(id:string)=>void,onCategory:(id:string)=>void}) {
 if(!d.comparable)return <Empty>当前实验不满足可比条件；保留原始结果，不绘制归因对比图。</Empty>;
 const categories=[...new Set<string>([...Object.keys(d.capabilities.left),...Object.keys(d.capabilities.right)])],metrics=Object.keys(d.left.metrics),names=['总体',...categories];
 const bar=(labels:string[],a:any[],b:any[],unit:string)=>({tooltip:{trigger:'axis'},legend:{data:['基线 A','候选 B']},grid:{left:65,right:20,bottom:75,top:50},xAxis:{type:'category',data:labels,axisLabel:{rotate:labels.length>4?20:0}},yAxis:{type:'value',name:unit,...(unit==='%'?{max:100}:{})},series:[{name:'基线 A',type:'bar',data:a,barMaxWidth:32},{name:'候选 B',type:'bar',data:b,barMaxWidth:32}]});
 const times=d.timing,modules=[...new Set<string>([...Object.keys(times.left.modules),...Object.keys(times.right.modules)])];
 const metricPct=(side:any,id:string)=>{const s=side.metrics[id]?.states||{},n=(s.passed||0)+(s.failed||0);return n?percent((s.passed||0)/n):null};
 return <><section><h2>总体与能力通过率</h2><Chart label="A/B总体及能力有效通过率" option={bar(names,[percent(d.left.stats.pass_rate),...categories.map(k=>percent(d.capabilities.left[k]?.pass_rate??null))],[percent(d.right.stats.pass_rate),...categories.map(k=>percent(d.capabilities.right[k]?.pass_rate??null))],'%')} onSelect={e=>onCategory(e.dataIndex===0?'':categories[e.dataIndex-1])}/><p className="muted">点击柱形查看对应类别用例。空白表示没有有效评分，不是 0%。</p></section>
 <section><h2>评分指标对比</h2>{metrics.length?<Chart label="A/B评分指标通过率" option={bar(metrics.map(id=>d.left.metrics[id].kind+' · '+id.slice(0,6)),metrics.map(id=>metricPct(d.left,id)),metrics.map(id=>metricPct(d.right,id)),'%')} onSelect={e=>onMetric(metrics[e.dataIndex])}/>:<Empty>暂无共同评分指标</Empty>}</section>
 <section><h2>响应与模块耗时</h2>{times.left.response.samples||times.right.response.samples?<Chart label="A/B已采集响应及模块耗时" option={bar(['响应',...modules],[times.left.response.mean_ms,...modules.map(k=>times.left.modules[k]?.mean_ms??null)],[times.right.response.mean_ms,...modules.map(k=>times.right.modules[k]?.mean_ms??null)],'ms')}/>:<Empty>没有已采集的可比耗时</Empty>}<p className="muted">已确认成功回合的均值，A {times.left.response.samples} / B {times.right.response.samples} 个响应样本。模块缺失不补零，重叠节点不相加为总耗时。</p></section></>
}
