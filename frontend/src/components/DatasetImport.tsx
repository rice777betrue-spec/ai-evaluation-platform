import {useContext,useState} from 'react';
import {World,useApi,useRead,useAction,useSubmit,type Item,type Version} from '../client';
import Overlay from './Overlay';
import {Button,Field,Pick,Notice} from './ui';
const fields:Record<string,string>={name:'用例名称',turns:'问题 / 多轮问题',references:'参考答案',category:'能力类别',tags:'标签',entry:'入口类型'};

export default function DatasetImport({datasets,onClose,onImported}:{datasets:Item[],onClose:()=>void,onImported:(d:string,v:string,number:number,count:number,skipped:number)=>void}) {
 const api=useApi(),submit=useSubmit(),a=useAction(),{project}=useContext(World),[file,F]=useState(''),[raw,Raw]=useState<any>(null),[mapping,M]=useState<Record<string,string>>({}),[mode,Mode]=useState('new'),[ds,D]=useState(''),[name,N]=useState(''),[duplicates,Dup]=useState('skip'),[drag,Drag]=useState(false);
 const preview=useRead(raw?JSON.stringify(mapping)+file:'',()=>api('/dataset-import/map',{rows:raw.rows,mapping}),null);
 const versions=useRead<Version[]>(ds,()=>api(`/datasets/${ds}/versions`),[]),latest=versions.data.at(-1),existing=useRead<any[]>(mode==='append'&&latest?latest.id:'',()=>api(`/dataset-versions/${latest!.id}/cases`),[]);
 const matches=new Set(existing.data.map(c=>JSON.stringify(c.turns))),priorCount=preview.data?.cases.filter((r:any)=>matches.has(JSON.stringify(r.case.turns))).length||0;
 async function choose(f:File){await a.act(async()=>{if(f.size>4*1024*1024)throw Error('文件超过 4 MiB');Raw(null);F(f.name);const content=await new Promise<string>((resolve,reject)=>{const r=new FileReader();r.onload=()=>resolve(String(r.result).split(',')[1]);r.onerror=()=>reject(Error('文件读取失败'));r.readAsDataURL(f)});const value=await api('/dataset-import/preview',{filename:f.name,content});Raw(value);M(value.mapping);N(f.name.replace(/\.[^.]+$/,''))},'')}
 async function download(fmt:string){await a.act(async()=>{const r=await fetch(`/api/v1/projects/${project!.id}/dataset-import/template/${fmt}`,{credentials:'same-origin',headers:project!.token?{Authorization:'Bearer '+project!.token}:{}});if(!r.ok)throw Error('模板下载失败');const u=URL.createObjectURL(await r.blob()),link=document.createElement('a');link.href=u;link.download='eval-template.'+fmt;link.click();setTimeout(()=>URL.revokeObjectURL(u),1000)},'模板已下载')}
 return <Overlay title="导入数据集" onClose={()=>{if(!a.busy&&(!raw||confirm('关闭并放弃这次导入预览？')))onClose()}}>
  <div className={'ux-dropzone '+(drag?'drag':'')} onDragOver={e=>{e.preventDefault();Drag(true)}} onDragLeave={()=>Drag(false)} onDrop={e=>{e.preventDefault();Drag(false);if(!a.busy&&e.dataTransfer.files[0])void choose(e.dataTransfer.files[0])}}>
   <strong>拖入文件，或选择文件</strong><p>Excel (.xlsx)、CSV、JSON、JSONL · 最多 4 MiB / 500 条 / 每条 32 轮</p><input aria-label="导入数据集文件" type="file" accept=".xlsx,.csv,.json,.jsonl" disabled={a.busy} onChange={e=>{if(e.target.files?.[0])void choose(e.target.files[0]);e.target.value=''}}/>
  </div><div className="actions">{['csv','json','jsonl'].map(fmt=><Button key={fmt} disabled={a.busy} onClick={()=>download(fmt)}>下载 {fmt.toUpperCase()} 模板</Button>)}</div>
  <Notice text={a.message||preview.error||versions.error||existing.error}/>
  {raw&&<><h3>字段映射 · {file}</h3><div className="ux-mapping">{Object.entries(fields).map(([key,title])=><Field key={key} title={title}><select aria-label={title} value={mapping[key]||''} onChange={e=>M({...mapping,[key]:e.target.value})}><option value="">{key==='turns'?'请选择问题字段':'不映射 / 自动生成'}</option>{raw.fields.map((f:string)=><option key={f}>{f}</option>)}</select></Field>)}</div>
  <p className="muted">多轮使用 JSON 数组，例如 ["第一问","追问"]；参考答案数组与轮次一一对应。没有参考答案时留空。</p>
  {preview.loading?<p role="status">正在校验映射…</p>:preview.data&&<><h3>数据预览 · {preview.data.cases.length} 条有效 / {preview.data.errors.length} 条错误</h3>
   {!!preview.data.errors.length&&<div className="notice" role="alert">{preview.data.errors.map((e:any)=><p key={e.row}>第 {e.row} 行：{e.message}</p>)}</div>}
   <div className="ux-preview-table"><table className="ctable"><thead><tr><th>原始行</th><th>名称 / 问题</th><th>轮次</th><th>参考答案 / 类别</th></tr></thead><tbody>{preview.data.cases.map((r:any)=><tr key={r.row}><td>{r.row}</td><td>{r.case.name}<details><summary>查看问题</summary>{r.case.turns.map((t:string,i:number)=><p key={i}>{i+1}. {t}</p>)}</details></td><td>{r.case.turns.length}</td><td>{r.case.references?.some(Boolean)?'已提供':'未提供'} · {r.case.category||'未分类'}</td></tr>)}</tbody></table></div>
   <h3>导入方式</h3><div className="columns"><Field title="导入方式"><select aria-label="导入方式" value={mode} onChange={e=>Mode(e.target.value)}><option value="new">创建新数据集</option><option value="append">追加到已有数据集（新版本）</option><option value="replace">替换内容为新版本（保留历史）</option></select></Field>{mode==='new'?<Field title="新数据集名称"><input maxLength={120} value={name} onChange={e=>N(e.target.value)}/></Field>:<Pick title="目标数据集" list={datasets} value={ds} onChange={D}/>}</div>
   <p>文件内重复 {preview.data.duplicates.length} 条{mode==='append'?`；与已有版本重复 ${priorCount} 条`:''}（按完整问题序列识别）。</p>
   {!!preview.data.duplicates.length&&<details><summary>重复用例位置</summary>{preview.data.duplicates.map((d:any)=><p key={d.row}>第 {d.row} 行与第 {d.duplicate_of} 行重复</p>)}</details>}
   <Field title="重复用例处理"><select aria-label="重复用例处理" value={duplicates} onChange={e=>Dup(e.target.value)}><option value="skip">跳过重复（保留原版本用例）</option><option value="keep">明确保留重复用例</option></select></Field>
   {mode==='replace'&&<p className="notice">只以此次导入内容创建新版本；原版本不删除、不修改。</p>}
   <div className="actions"><Button variant="primary" disabled={a.busy||!!preview.data.errors.length||!preview.data.cases.length||versions.loading||existing.loading||!!versions.error||!!existing.error||(mode==='new'?!name.trim():!ds)} onClick={()=>a.act(async()=>{const v=await submit('/dataset-import/confirm',{mode,name:mode==='new'?name:null,dataset_id:mode==='new'?null:ds,base_number:mode==='new'?0:latest?.number||0,duplicate_policy:duplicates,cases:preview.data.cases.map((r:any)=>r.case)});onImported(v.dataset_id,v.id,v.number,v.count,v.skipped)},'导入完成，已创建新版本')}>确认导入并发布新版本</Button></div>
  </>}
  </>}
 </Overlay>
}
