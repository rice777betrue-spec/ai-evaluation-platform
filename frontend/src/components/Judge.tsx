import {useLayoutEffect,useState} from 'react';
import {useApi,useAction,useRead} from '../client';
import {Button,Field,Notice} from './ui';

type Connection={endpoint:string,model:string};
type Row={id:string,label:string};
type Settings=Partial<Connection & {revision:string,number:number,display_name:string,note:string,website:string,models:Row[],authorized:boolean,credential_required:boolean,allow_history:boolean,allow_evidence:boolean}>;
const idOK=(id:string)=>/^[a-zA-Z0-9_.:/-]{1,128}$/.test(id);
export function Judge({archived=false}:{archived?:boolean}){
 const api=useApi(), action=useAction(), [rev,refresh]=useState(0);
 const saved=useRead<Settings|null>('judge',()=>api('/judge-settings'),null,rev);
 const catalog=useRead<Connection[]>('catalog',()=>api('/model-catalog'),[]);
 const [ticket,J]=useState(''),[proof,P]=useState('');
 const [url,U]=useState(''),[key,K]=useState(''),[reuse,R]=useState(false),[name,N]=useState(''),[note,T]=useState(''),[site,V]=useState(''),[bound,Q]=useState('');
 const [model,M]=useState(''),[rows,L]=useState<Row[]>([]),[available,F]=useState<string[]>([]),[manual,S]=useState(false),[draft,D]=useState(''),[alias,B]=useState(''),[hint,G]=useState('');
 const [auth,A]=useState(false),[history,H]=useState(false),[evidence,E]=useState(false),[checked,C]=useState(false);
 function changeEndpoint(s:string,m='',typing=false){J('');P('');U(s);M(m);if(!typing||bound){K('');Q('')}R(false);A(false);H(false);E(false);L(m?[{id:m,label:''}]:[]);F([]);S(false);D('');B('');G('');C(false)}
 useLayoutEffect(()=>{const d=saved.data;if(d){changeEndpoint(d.endpoint||'',d.model);if(d.models)L(d.models);R(!!d.credential_required);N(d.display_name||'');T(d.note||'');V(d.website||'');A(!!d.authorized);H(!!d.allow_history);E(!!d.allow_evidence)}},[saved.data]);
 if(!saved.data||saved.loading)return <section><h2>评分模型连接</h2><Notice text={saved.error||'正在读取模型配置…'}/></section>;
 const d=saved.data,matched=d.endpoint===url.trim()&&d.model===model.trim();
 const credential={credential:key.trim()||null,reuse_revision:!key.trim()&&reuse?d.revision:null};
 function add(id:string,label=''){
   id=id.trim(); if(!idOK(id)){G('请输入服务商使用的实际模型 ID，例如 team/model。');return false}
   if(!rows.some(r=>r.id===id)&&rows.length>=100){G('最多保存 100 个模型，请先移除不用的模型。');return false}
   L(old=>old.some(r=>r.id===id)?old.map(r=>r.id===id&&label?{id,label}:r):[...old,{id,label}]);M(id);C(false);G('');return true;
 }
 return <section className="judge-setup"><h2>评分模型连接</h2><p>在这里设置给回答打分的模型，可使用本地服务、云服务或中转站。</p>
 <fieldset disabled={archived||action.busy}>
 <div className="judge-pair"><Field title="名称（选填）"><input value={name} maxLength={100} placeholder="例如：我的模型服务" onChange={e=>N(e.target.value)}/></Field><Field title="备注（选填）"><input value={note} maxLength={300} placeholder="方便自己辨认，不要填写密钥" onChange={e=>T(e.target.value)}/></Field></div>
 <Field title="官网链接（选填）"><input maxLength={240} placeholder="https://example.com" value={site} onChange={e=>V(e.target.value)}/></Field>
 <Field title="API Key"><input aria-label="API Key" type="password" autoComplete="new-password" placeholder={reuse?'已保存于当前进程，留空沿用；重启后须重填':'粘贴服务商提供的 Key；本地无认证可留空'} value={key} onChange={e=>{K(e.target.value);Q(url.trim());F([]);C(false)}}/></Field>
 <Field title="API 请求地址"><input aria-label="API 请求地址" onBlur={()=>{if(key&&url.trim())Q(url.trim())}} value={url} maxLength={240} placeholder="例如：https://openrouter.ai/api/v1" onChange={e=>changeEndpoint(e.target.value,'',true)}/></Field>
 <details open={action.message.includes('尚未获准')||!!ticket||undefined}><summary>首次使用新地址</summary><p>在运行中台的电脑上确认一次即可，不会发送 Key 或评测内容。</p><Button disabled={!url.trim()} onClick={()=>action.act(async()=>{const t=await api('/judge-settings/address-request',{endpoint:url.trim()});J(t.file);P('')},'请打开本机确认文件，核对地址。')}>生成本机确认码</Button>
 {ticket&&<><p>在文件资源管理器的地址栏粘贴下面的路径。核对文件里的 API 地址，再输入确认码（3 分钟有效）。</p><code>{ticket}</code><Field title="本机确认码"><input type="password" autoComplete="off" maxLength={12} value={proof} onChange={e=>P(e.target.value)}/></Field><Button disabled={proof.trim().length!==12} onClick={()=>action.act(async()=>{await api('/judge-settings/address-confirm',{endpoint:url.trim(),code:proof.trim()});P('');J('')},'地址已确认。现在可以获取模型列表或保存配置。')}>确认此地址</Button></>}</details>
 <Field title="默认模型"><input aria-label="默认模型" maxLength={128} placeholder="也可以直接输入模型 ID 后保存" value={model} onChange={e=>{M(e.target.value);C(false)}}/></Field>
 <div className="judge-models" role="region" aria-label="模型列表"><div className="judge-bar"><div><h3>模型列表</h3><small>选择作为默认模型，或手动添加。</small></div><div className="actions">
 <Button disabled={!url.trim()} onClick={()=>action.act(async()=>{F([]);const ids:string[]=await api('/judge-settings/models',{endpoint:url.trim(),...credential});F(ids);if(!ids.length)throw Error('服务返回空列表，请手动添加模型。');if(ids.length===1&&!model)add(ids[0])},'已读取模型目录，未发送评测内容。')}>获取模型列表</Button><Button onClick={()=>{S(!manual);G('')}}>{manual?'取消添加':'＋ 手动添加'}</Button></div></div>
 {available.length>0&&<Field title={`从服务返回的 ${available.length} 个模型中添加`}><select aria-label="可用模型" value="" onChange={e=>e.target.value&&add(e.target.value)}><option value="">选择模型…</option>{available.map(id=><option key={id}>{id}</option>)}</select></Field>}
 {manual&&<div className="judge-add"><Field title="显示名称（选填）"><input maxLength={128} value={alias} onChange={e=>B(e.target.value)}/></Field><Field title="实际请求模型"><input maxLength={128} value={draft} onChange={e=>D(e.target.value)}/></Field><Button disabled={!draft.trim()} onClick={()=>{if(add(draft,alias.trim())){D('');B('');S(false)}}}>添加到列表</Button></div>}
 {hint&&<Notice text={hint}/>}
 {rows.length?<div className="judge-scroll"><table><thead><tr><th>使用</th><th>显示名称</th><th>实际请求模型</th><th>操作</th></tr></thead><tbody>{rows.map(r=><tr key={r.id}><td><input type="radio" name="judge-model" aria-label={'使用 '+r.id} checked={model===r.id} onChange={()=>{M(r.id);C(false)}}/></td><td>{r.label||r.id}</td><td><code>{r.id}</code></td><td><Button variant="ghost" aria-label={'移除 '+r.id} onClick={()=>{L(rows.filter(x=>x.id!==r.id));if(model===r.id)M('');C(false)}}>移除</Button></td></tr>)}</tbody></table></div>:<p className="judge-empty">还没有模型。获取服务的模型列表，或手动添加一个模型 ID。</p>}
 </div>
 <label className="check"><input type="checkbox" checked={auth} onChange={e=>{A(e.target.checked);C(false)}}/>允许本项目用此模型评分</label>
 <details><summary>高级：允许发送哪些评分材料？</summary><p>历史对话与运行证据默认不发送。非本机评分材料还须单独批准。</p>{[['允许选用历史对话',history,H],['允许选用运行证据',evidence,E]].map(([n,v,f])=><label key={String(n)} className="check"><input type="checkbox" checked={Boolean(v)} onChange={e=>(f as (v:boolean)=>void)(e.target.checked)}/>{String(n)}</label>)}</details>
 <div className="actions"><Button variant="primary" disabled={!url.trim()||!idOK(model.trim())||manual} onClick={()=>action.act(async()=>{await api('/judge-settings',{endpoint:url.trim(),model:model.trim(),display_name:name.trim(),note:note.trim(),website:site.trim(),models:rows,...credential,authorized:auth,allow_history:history,allow_evidence:evidence},'PUT');K('');C(false);refresh(n=>n+1)},auth?'已保存，下次评测将使用当前模型。':'已保存；尚未授权评分。')}>保存模型配置</Button>
 <Button disabled={!matched||!auth||!d.authorized||!!key} onClick={()=>action.act(async()=>{await api('/judge-settings/check',{});C(true)},'已验证服务与模型')}>测试连接</Button><Button disabled={!matched||!auth||!d.authorized||!!key} onClick={()=>{if(window.confirm('仅发送一条固定测试消息，不发送项目内容。服务商可能计费，继续吗？'))action.act(async()=>{await api('/judge-settings/fixed-probe',{})},'模型已回复测试消息，未使用评测数据。')}}>试发一条消息</Button></div>
 <small>{d.number?`配置版本 ${d.number}`:'尚未配置'}{checked?' · 已验证模型列表，不代表完成评分':''}</small>
 <details><summary>使用共享连接</summary><Notice text={catalog.error}/>{catalog.data.length?<Field title="公开连接"><select aria-label="公开连接" value="" onChange={e=>{const item=catalog.data[Number(e.target.value)];if(e.target.value&&item)changeEndpoint(item.endpoint,item.model)}}><option value="">选择并填入草稿</option>{catalog.data.map((s,i)=><option key={i} value={i}>{s.model} · {s.endpoint}</option>)}</select></Field>:<p>管理员尚未发布共享连接。可以直接填写上方表单。</p>}</details>
 </fieldset><Notice text={action.message}/></section>
}
