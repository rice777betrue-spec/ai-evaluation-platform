import {useContext,useState} from 'react';
import {World,useApi,useRead,label,type Task} from '../client';
import {Button,Field,Empty,Notice} from '../components/ui';
import {sourceText} from '../components/Simulation';
export default function ReportList(){
 const api=useApi(), {go}=useContext(World), [search,Search]=useState('');
 const tasks=useRead<Task[]>('reports',()=>api('/tasks'),[]);
 if(tasks.error||tasks.loading)return <Notice text={tasks.error||'正在读取报告…'}/>;
 const filtered=tasks.data.filter(t=>`${t.id} ${label(t.lifecycle)} ${sourceText(t.source)}`.includes(search.trim()));
 return <section><h2>任务报告</h2><Field title="查找任务报告"><input value={search} onChange={e=>Search(e.target.value)} placeholder="任务编号、来源或状态"/></Field>
 {!filtered.length&&<Empty>{tasks.data.length?'没有匹配的报告':'暂无任务报告'}</Empty>}
 {filtered.map(t=><div className="row" key={t.id}><code>{t.id.slice(0,10)}</code><span>{label(t.lifecycle)} · {sourceText(t.source)}</span><Button onClick={()=>go('report/'+t.id)}>查看报告</Button></div>)}
 </section>
}
