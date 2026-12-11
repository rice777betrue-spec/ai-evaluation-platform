import {useState} from 'react';
import {Button, Field, Notice} from './ui';
import type {CaseSpec} from '../client';
export type DraftCase = {spec?:CaseSpec|null,name:string, turns:string[], category?:string|null,references?:(string|null)[]|null};
function parseFile(raw:string):DraftCase[]{
 const doc=JSON.parse(raw);if(doc.format!=='eval-cases-v1'||!Array.isArray(doc.cases)||!doc.cases.length||doc.cases.length>500)throw Error('需要 eval-cases-v1 文件，包含 1 至 500 条用例。');
 const text=(x:unknown,max:number)=>typeof x==='string'&&x.trim().length>0&&x.length<=max;
 return doc.cases.map((c:any,i:number)=>{if(!c||(c.category!=null&&!["业务路由","模型能力","Prompt 效果","记忆能力","多轮对话"].includes(c.category))||!text(c.name,120)||!Array.isArray(c.turns)||!c.turns.length||c.turns.length>32||!c.turns.every((t:unknown)=>text(t,16000))||(c.references!=null&&(!Array.isArray(c.references)||c.references.length!==c.turns.length||!c.references.every((t:unknown)=>t===null||text(t,16000)))))throw Error(`第 ${i+1} 条用例名称、轮次或参考答案无效。`);const s=c.spec;
 if(s!=null&&(!['any','model','business','agent'].includes(s.entry??'any')||typeof(s.initial_state??'')!=='string'||(s.initial_state??'').length>2000||![['tags',24,120],['metric_version_ids',32,32]].every(([key,max,len])=>{const a=s[String(key)]??[];return Array.isArray(a)&&a.length<=Number(max)&&a.every(x=>text(x,Number(len)))})))throw Error(`第 ${i+1} 条用例配置无效`);
 return {spec:s?{entry:s.entry,tags:s.tags,metric_version_ids:s.metric_version_ids,initial_state:s.initial_state}:null,category:c.category??null,name:c.name,turns:c.turns,references:c.references??null}});
}
export default function CaseExchange({rows,review,exportOnly=false}:{rows:DraftCase[],review:(v:DraftCase[])=>void,exportOnly?:boolean}){
 const [message,M]=useState('');return <details><summary>{exportOnly?"导出用例":"导入与导出用例"}</summary><p>{exportOnly?'导出仅包含题库字段，不含项目凭据；指标版本仅在原项目有效。':'导入仅生成待审核草稿，不写入历史版本；导出不含项目凭据。'}</p><Button disabled={!rows.length} onClick={()=>{const a=document.createElement('a');const u=URL.createObjectURL(new Blob([JSON.stringify({format:'eval-cases-v1',cases:rows.map(({name,turns,references,category,spec})=>({name,turns,references,category,spec}))},null,2)],{type:'application/json'}));a.href=u;a.download='dataset-cases.json';a.click();setTimeout(()=>URL.revokeObjectURL(u),1000)}}>导出用例 JSON</Button>{!exportOnly&&<Field title="导入用例 JSON"><input type="file" accept=".json,application/json" onChange={async e=>{const f=e.target.files?.[0];e.target.value='';if(!f)return;try{if(f.size>4*1024*1024)throw Error('文件超过 4 MiB');const v=parseFile(await f.text());review(v);M('请逐条审核后发布。')}catch(err){M(err instanceof Error?err.message:String(err))}}}/></Field>}<Notice text={message}/></details>
}
