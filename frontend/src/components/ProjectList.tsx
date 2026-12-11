import {useContext,useState} from 'react';
import {World,useApi,useRead,useAction,type Project} from '../client';
import {Button,Field,Notice} from './ui';
export default function ProjectList({version,onSaved}:{version:number,onSaved:()=>void}){
 const {known,project,authorize}=useContext(World),a=useAction();
 return <section><h2>项目列表</h2><p className="muted">此浏览器已授权的项目会自动恢复。其他项目可导入访问凭据。</p>
 {!known.length&&<p>还没有已授权的项目，可在下方创建或授权。</p>}
 <Notice text={a.message}/>{known.map(p=><div className="row" key={p.id}><strong>{p.name}</strong><span>{p.archived?'已归档':''}</span>{p.id===project?.id?<span>当前项目</span>:<Button disabled={a.busy} onClick={()=>a.act(()=>authorize(p),'已切换项目')}>切换至此项目</Button>}</div>)}
 {project&&<ProjectInfo key={project.id} project={project} version={version} onSaved={onSaved}/>}</section>
}
function ProjectInfo({project,version,onSaved}:{project:Project,version:number,onSaved:()=>void}){
 const api=useApi(), {forget,authorize,notify}=useContext(World), a=useAction(),[rev,R]=useState(0),[edit,E]=useState(false),[name,N]=useState(''),[desc,D]=useState('');
 const profile=useRead('profile',()=>api('/profile'),null,rev+version);
 return <><p>{profile.data?.description||'尚未填写项目描述'}</p><Notice text={profile.error||a.message}/>{!project.archived&&<div className={edit ? undefined : 'project-list-actions'}>
 {edit?<div className="project-edit-form"><Field title="编辑项目名称"><input value={name} maxLength={120} onChange={e=>N(e.target.value)}/></Field><Field title="编辑项目描述"><textarea value={desc} maxLength={2000} onChange={e=>D(e.target.value)}/></Field><div className="actions"><Button disabled={a.busy||!name.trim()} onClick={()=>a.act(async()=>{await authorize({...project,...await api('/details',{name:name.trim(),description:desc.trim()},'PATCH')});R(rev+1);onSaved();E(false)},'项目资料已保存')}>保存项目资料</Button><Button onClick={()=>E(false)}>取消编辑</Button></div></div>:<Button disabled={!profile.data} onClick={()=>{N(project.name);D(profile.data.description||'');E(true)}}>编辑项目资料</Button>}
 <Button disabled={a.busy} onClick={()=>{if(confirm(`删除「${project.name}」？项目资料、模型连接和令牌将永久失效。含有关联对象、数据或历史评测的项目不能删除，可改为归档。`))a.act(async()=>{await api('',undefined,'DELETE');await forget(project.id);notify('空项目已删除。')})}}>删除空项目</Button>
 </div>}</>
}
