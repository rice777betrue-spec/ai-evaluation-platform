// Seed a NEW project only: no changes to any existing project and no judge authorization.
import {request,type Project} from '../client';
export async function seedTour(authorize:(p:Project)=>Promise<void>){
 const p=await request('/projects','',{name:'DEV-003B 合成演示'});
 try {
 const api=(url:string,body:object)=>request(`/projects/${p.id}${url}`,p.token,body);
 const target=await api('/targets',{name:'隔离业务模拟器',adapter:'mock.business'});await api('/targets',{name:'直接模型模拟器',adapter:'mock.llm'});
 const metric=await api('/metrics',{name:'已观测记忆操作',rule:{kind:'behavior',value:'memory',state:'completed',critical:true}});
 const ai=await api('/metrics',{name:'回复切题性（未授权裁判）',rule:{kind:'ai_geval',value:'回答应切题且不虚构事实',threshold:.7}});
 const prompt=await api('/prompts',{name:'简洁中文回答',content:'简洁回答，未知时说明原因。'});await api(`/prompts/${prompt.id}/publish`,{});
 const ds=await api('/datasets',{name:'记忆回读 · 合成样本'});const v=await api(`/datasets/${ds.id}/versions`,{cases:[{name:'写入与读取',turns:['remember 蓝色','recall'],references:['stored','蓝色']},{name:'不需要读取',turns:['你好'],references:[null]}]});
 const run=await api('/tasks',{target_id:target.id,dataset_version_id:v.id,metric_version_ids:[metric.id,ai.id],client_key:crypto.randomUUID()});
 await authorize(p);return run.id as string;
 }catch(error){await authorize(p);throw error}
}

// Only user-triggered, always a fresh project. All results come from the worker.
export async function seedComparison(authorize:(p:Project)=>Promise<void>){
 const p=await request('/projects','',{name:'DEV-003C · 合成实验'});await authorize(p);
 const api=(path:string,body:object)=>request(`/projects/${p.id}${path}`,p.token,body);
 const t=await api('/targets',{name:'文本模型模拟器',adapter:'mock.llm'});
 const d=await api('/datasets',{name:'输入规范化 · 合成回归集'});
 const v=await api(`/datasets/${d.id}/versions`,{cases:[{name:'小写输入',turns:['hello'],references:['HELLO']},{name:'已规范输入',turns:['HELLO'],references:['HELLO']}]});
 const m=await api('/metrics',{name:'包含规范确认语',rule:{kind:'contains',value:'HELLO'}});
 const arm={target_id:t.id};await api('/experiment-pairs',{client_key:crypto.randomUUID(),dataset_version_id:v.id,metric_version_ids:[m.id],variable:'inference',a:{...arm,name:'基线 · 默认参数'},b:{...arm,name:'候选 · 大写模拟',inference:{temperature:1}}});
}
