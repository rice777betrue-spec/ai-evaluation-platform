import {useContext,useState} from 'react';
import {World,useApi,useRead,useAction,type Target} from '../client';
import {Button,Empty,Notice} from './ui';
export default function OverviewActions(){
 const api=useApi(),{go}=useContext(World),q=useRead<Target[]>('targets',()=>api('/targets'),[]),a=useAction(),[results,S]=useState<Record<string,{ok:boolean,when:string}>>({});
 return <><section><h2>连接状态</h2><p className="muted">手动检测当前项目的模拟被测对象；未检测不表示离线。此处不调用裁判。</p><Notice text={a.message||q.error}/>{q.loading?<p>正在读取对象…</p>:!q.data.length?<Empty>先在项目与模型注册对象</Empty>:q.data.map(t=><div className="row" key={t.id}><b>{t.name}</b><small>{results[t.id]?`${results[t.id].ok?'可连接':'不可连接'} · ${results[t.id].when}`:'本页尚未检测'}</small><Button disabled={a.busy} onClick={()=>a.act(async()=>{const h=await api(`/targets/${t.id}/health`);S(old=>({...old,[t.id]:{ok:h.healthy,when:new Date().toLocaleString()}}))},'')}>检测连接</Button></div>)}</section><section><h2>快捷入口</h2><div className="actions">{[['bench','即时评测'],['tasks','任务列表'],['experiments','历史实验'],['failures','报告和回归']].map(([k,v])=><Button key={k} onClick={()=>go(k)}>{v} →</Button>)}</div></section></>
}
