import {useContext,useRef} from 'react';
import {World,request,useAction} from '../client';
import {Button,Notice} from './ui';

export default function ProjectAccess(){
 const {project,authorize,forget,notify}=useContext(World),a=useAction(),file=useRef<HTMLInputElement>(null);
 async function download(){
  if(!project)return;
  const access=project.token?{origin:location.origin,project_id:project.id,name:project.name,token:project.token}:await request('/browser-session/export','',{project_id:project.id});
  const blob=new Blob([JSON.stringify(access,null,2)],{type:'application/json'});
  const url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download='project-access.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),10000);
 }
 return <><div className="actions"><Button disabled={a.busy} onClick={()=>file.current?.click()}>导入项目访问凭据</Button>{project&&<><Button disabled={a.busy} onClick={()=>a.act(download,'已下载项目访问凭据，请妥善保管。')}>保存当前项目访问凭据</Button><Button variant="ghost" disabled={a.busy} onClick={()=>{if(confirm('忘记此浏览器对当前项目的授权？不会删除项目或历史数据；再次访问需导入凭据。请确保已保存访问凭据。'))void a.act(()=>forget(project.id),'已忘记浏览器授权。')}}>忘记此项目授权</Button></>}</div>
 <input ref={file} type="file" accept=".json" hidden aria-label="导入项目访问凭据文件" onChange={e=>{const f=e.currentTarget.files?.[0];e.currentTarget.value='';if(f)void a.act(async()=>{
  if(f.size>8192)throw Error('凭据文件过大');let v;try{v=JSON.parse(await f.text())}catch{throw Error('不是有效的项目访问凭据')}
  if(v.origin!==location.origin||!/^[a-f0-9]{32}$/.test(v.project_id??'')||typeof v.token!=='string'||!/^[A-Za-z0-9_-]{16,256}$/.test(v.token))throw Error('文件不属于当前中台地址或格式错误；未发送令牌。');
  const projects=await request('/projects',v.token),p=projects.find((p:{id:string})=>p.id===v.project_id);if(!p)throw Error('该项目未授权');await authorize({...p,token:v.token});notify(`项目「${p.name}」已授权并切换。`);
 },'项目已授权并切换；此浏览器会记住已授权项目。')}}/><Notice text={a.message}/></>;
}
