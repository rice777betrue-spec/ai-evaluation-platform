import {useState} from 'react';
import {useApi,useOptions,useRead,useAction,type Version} from '../client';
import {usePromptOptions} from './Prompts';
import {Button,Field,Pick,Notice} from './ui';
type Profile={description:string,project_type:string,target_id:string|null,dataset_id:string|null,dataset_version_id:string|null,metric_version_id:string|null,prompt_version_id:string|null};
export default function ProjectProfile({archived,onSaved}:{archived:boolean,onSaved:()=>void}){
 const [open,S]=useState(false);return <section><h2>项目配置</h2><p>设置项目说明与新建批量任务的预选项。不会更改已有任务或授予模型调用权限。</p><Button onClick={()=>{if(!open||confirm('关闭配置表单？未保存的编辑会丢失。'))S(!open)}}>{open?'关闭配置':'查看项目配置'}</Button>{open&&<Loader archived={archived} onSaved={onSaved}/>}</section>
}
function Loader({archived,onSaved}:{archived:boolean,onSaved:()=>void}){const api=useApi(),q=useRead<Profile|null>('profile',()=>api('/profile'),null);return q.data?<Editor initial={q.data} archived={archived} onSaved={onSaved}/>:<Notice text={q.error||'正在加载项目配置…'}/>}
function Editor({initial,archived,onSaved}:{initial:Profile,archived:boolean,onSaved:()=>void}){
 const api=useApi(),a=useAction(),opts=useOptions(),ps=usePromptOptions(),[p,S]=useState(initial),set=(patch:Partial<Profile>)=>S({...p,...patch});const vs=useRead<Version[]>(p.dataset_id||'',()=>api(`/datasets/${p.dataset_id}/versions`),[]);const caps=useRead(p.target_id||'',()=>api(`/targets/${p.target_id}/capabilities`),null);
 return <fieldset disabled={archived||a.busy}><legend>本项目设置</legend><Field title="项目描述"><textarea aria-label="项目描述" value={p.description} maxLength={2000} onChange={e=>set({description:e.target.value})}/></Field><Field title="项目类型"><input aria-label="项目类型" value={p.project_type} maxLength={120} onChange={e=>set({project_type:e.target.value})}/></Field><div className="columns">
 <Pick title="默认对象" list={opts.data.targets} value={p.target_id||''} onChange={v=>set({target_id:v||null,prompt_version_id:null})}/><Pick title="默认数据集" list={opts.data.datasets} value={p.dataset_id||''} onChange={v=>set({dataset_id:v||null,dataset_version_id:null})}/><Pick title="默认数据集版本" list={vs.data.map(v=>({id:v.id,name:`版本 ${v.number}`}))} value={p.dataset_version_id||''} onChange={v=>set({dataset_version_id:v||null})}/><Pick title="默认指标版本" list={opts.data.metrics} value={p.metric_version_id||''} onChange={v=>set({metric_version_id:v||null})}/>{caps.data?.mode==='model'&&caps.data.system_prompt&&<Pick title="默认 Prompt 版本" list={ps.data} value={p.prompt_version_id||''} onChange={v=>set({prompt_version_id:v||null})}/>}</div>
 <Button disabled={!!(opts.error||ps.error||vs.error||caps.error)||opts.loading||vs.loading||caps.loading} onClick={()=>a.act(async()=>{S(await api('/profile',p,'PUT'));onSaved()},'已保存项目配置')}>保存项目配置</Button><Notice text={a.message||opts.error||ps.error||vs.error||caps.error}/></fieldset>
}
