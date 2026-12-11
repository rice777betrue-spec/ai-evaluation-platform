import {useEffect,useRef,useState} from 'react';
import {request,type Project} from './client';

type Session={projects:Project[];selected:string;expired?:boolean};
// No tokens in localStorage/sessionStorage. The browser holds an HttpOnly cookie.
export function useProjectSession(memoryOnly=false){
 const [known,K]=useState<Project[]>([]),[pid,P]=useState('');
 const [loading,L]=useState(!memoryOnly),[error,E]=useState(''),[busy,B]=useState(false);
 const queue=useRef(Promise.resolve());
 function apply(s:Session){K(s.projects);P(s.selected);E(s.expired?'部分项目授权已过期或撤销，请重新导入访问凭据。':'')}
 async function restore(){L(true);E('');try{apply(await request('/browser-session'))}catch(e){E(`未能恢复项目，请检查中台连接后重试。${e instanceof Error?e.message:''}`)}finally{L(false)}}
 useEffect(()=>{if(!memoryOnly)void restore()},[]);
 function change(action:()=>Promise<Session>){
  B(true);
  const op=queue.current.then(action).then(s=>{apply(s)});
  queue.current=op.catch(()=>{});
  return op.catch(e=>{E(e instanceof Error?e.message:String(e));throw e}).finally(()=>B(false));
 }
 async function authorize(p:Project){
  if(memoryOnly){K(old=>[...old.filter(v=>v.id!==p.id),p]);P(p.id);return}
  await change(()=>p.token?request('/browser-session/remember',p.token,{}):request('/browser-session/select','',{project_id:p.id}));
 }
 async function select(id:string){
  if(memoryOnly){P(id);return}
  await change(()=>request('/browser-session/select','',{project_id:id}));
 }
 async function forget(id:string){
  if(memoryOnly){K(old=>old.filter(p=>p.id!==id));if(pid===id)P('');return}
  await change(()=>request('/browser-session','',{project_id:id},'DELETE'));
 }
 return {known,pid,loading,error,busy,restore,authorize,select,forget};
}
