import TraceDrawer from '../components/TraceDetail';
import Overlay from '../components/Overlay';
import FailureCapture from '../components/FailureCapture';
import RuntimeStats from '../components/RuntimeStats';
import {Play,RotateCcw} from 'lucide-react';
import {durationText,evidenceText} from '../components/runText';
import {sourceText} from '../components/Simulation';
import {ScoreList} from '../components/ScoreList';
import {useContext,useEffect,useRef,useState} from 'react';import {World,useApi,useOptions,useRead,useAction,useSubmit,terminal,label} from '../client';import {Button,Field,Pick,Notice,Empty,Json} from '../components/ui';
import {usePromptOptions} from '../components/Prompts';
type Reply={id:string,input:string,turn:any,spans:any[],assessment:string,resultId:string,conversationMode:string};
export default function Bench({initialTarget,evaluationMode}:{initialTarget:string,evaluationMode?:"model"|"business"}){const api=useApi(),submit=useSubmit(),{dirty,go,detour,benchDraft:d,project,rememberBench}=useContext(World),a=useAction(),[rev,R]=useState(0),opts=useOptions(rev),[target,T]=useState<string>(d?.target??''),[metric,M]=useState<string>(d?.metric??''),[ai,A]=useState<string>(d?.ai??''),[criteria,C]=useState<string>(d?.criteria??''),[threshold,F]=useState<string>(d?.threshold??'0.7'),[ds,D]=useState<string>(d?.ds??''),[input,I]=useState<string>(d?.input??''),[prompt,P]=useState<string>(d?.prompt??''),[temp,K]=useState<string>(d?.temp??''),[rid,J]=useState<string>(d?.rid??''),[replies,U]=useState<Reply[]>(d?.replies??[]),[mode,G]=useState<string>(d?.mode??'debug'),[rule,H]=useState<string>(d?.rule??''),[caseName,N]=useState<string>(d?.caseName??''),[pollError,E]=useState(''),[attempt,Q]=useState(0);const [pv,PV]=useState<string>(d?.pv??''),prompts=usePromptOptions();const picked=useRef(!!d?.target);const [pendingTarget,PendingTarget]=useState(initialTarget&&d?.target&&initialTarget!==d.target?initialTarget:'');const [extras,Extras]=useState<string[]>(d?.extras??[]),[conversation,Conversation]=useState(d?.conversation??(evaluationMode?'single':'multi'));const targets=opts.data.targets.filter(t=>!evaluationMode||(evaluationMode==='model'?['mock.llm','xiyue.model'].includes(t.adapter):['mock.business','xiyue.business','mock.agent'].includes(t.adapter)));
useEffect(()=>{if(!picked.current&&initialTarget&&opts.data.targets.some(t=>t.id===initialTarget)){picked.current=true;T(initialTarget)}},[initialTarget,opts.data.targets]);const caps=useRead(target,()=>api(`/targets/${target}/capabilities`),null);const [selectedReply,SelectReply]=useState<string>(d?.selectedReply??''),[tail,Tail]=useState<string>(d?.tail??''),[traceId,TraceId]=useState(''),[panel,Panel]=useState('');const last=replies.find(r=>r.id===selectedReply)??replies.at(-1);const active=!!rid;const selected=[...new Set([metric,ai,...extras].filter(Boolean))];useEffect(()=>{dirty(!!(input||criteria||rule||caseName||prompt||temp));return()=>dirty(false)},[input,criteria,rule,caseName,prompt,temp]);
const [budget,setBudget]=useState<string>(d?.budget??'');
const real=caps.data?.source==='real';
const jump=(path:string)=>detour(path,{target,metric,ai,criteria,threshold,ds,input,prompt,temp,mode,rule,caseName,pv,replies,budget,extras,conversation,tail,selectedReply});
useEffect(()=>{rememberBench({target,metric,ai,criteria,threshold,ds,input,prompt,temp,mode,rule,caseName,pv,replies,budget,extras,conversation,tail,selectedReply,rid})},[target,metric,ai,criteria,threshold,ds,input,prompt,temp,mode,rule,caseName,pv,replies,budget,extras,conversation,tail,selectedReply,rid]);
const judge=useRead(mode==='score'?'judge':'',()=>api('/judge-settings'),null);const rules=opts.data.metrics.filter(v=>v.kind!=='ai_geval'), judges=opts.data.metrics.filter(v=>v.kind==='ai_geval');
async function readReply(id:string){const run=await api('/runs/'+id),[cr]=await api(`/runs/${id}/case-results`),detail=await api('/case-results/'+cr.id),turn=detail.turns.at(-1),spans=turn?.trace?await api(`/traces/${turn.trace.id}/spans`):[];return {id,input:run.snapshot.request.input,turn,spans,assessment:cr.assessment,resultId:cr.id,conversationMode:run.snapshot.request.session_mode||'multi'}}
useEffect(()=>{if(!rid)return;let live=true,timer:ReturnType<typeof setTimeout>;E('');async function poll(){try{const r=await api(`/tasks/${rid}/progress`);if(!terminal(r.lifecycle)){if(live)timer=setTimeout(poll,250);return}const v=await readReply(rid);if(live){U(old=>old.some(x=>x.id===v.id)?old:[...old,v]);SelectReply(v.id);Tail(conversation==='multi'?v.id:'');J('')}}catch(e){if(live)E(String(e))}}poll();return()=>{live=false;clearTimeout(timer)}},[rid,attempt]);
const composer=useRef<HTMLTextAreaElement>(null);
const session=useRead(tail&&!active?tail:'',()=>api(`/tasks/${tail}/conversation`),null,attempt);
useEffect(()=>{if(!tail||active)return;const t=setInterval(()=>Q(n=>n+1),15000);return()=>clearInterval(t)},[tail,active]);
const frozen=active||a.busy||!!tail;
async function boundary(next=conversation){
 if(tail){const closed=await api(`/tasks/${tail}/conversation/close`,{});if(!closed.closed){
  for(let n=0;n<30;n++){await new Promise(r=>setTimeout(r,500));const state=await api(`/tasks/${tail}/conversation`);if(state.state!=='closing'&&state.state!=='active')break;if(n===29)throw Error('会话仍在安全释放，请稍后重试。不会重发问题。')}
 }
 const confirmed=await api(`/tasks/${tail}/conversation/close`,{});if(!confirmed.closed)throw Error('会话尚未确认安全释放，请稍后重试；不会重发问题。')
 }
 Tail('');Conversation(next);I('');composer.current?.focus();
}

const hint=pendingTarget?'请确认切换对象；不会续接其他对象的会话。':project?.archived?'项目已归档，只能查看记录。':active?'正在获取本轮结果…':!target?'先选择被测对象。':caps.data?.dispatch_ready===false?(caps.data.connection_message||'请先验证设备连接。'):!caps.data?(caps.error||'正在读取对象配置…'):tail&&(!session.data?.can_continue)?(session.loading?'正在核对会话状态…':session.error||'本次会话已结束、过期或不可续接。请点击新对话；已有结果仍保留。'):mode==='score'&&!selected.length?'选择至少一项评分标准后即可发送。':real&&budget!==''&&(!Number.isInteger(Number(budget))||Number(budget)<1)?'请输入正整数毫秒。':!input.trim()?(conversation==='single'?'输入下一道独立问题；不携带前题上下文。':'输入问题或继续追问。'):'';
const advanced=real||caps.data?.system_prompt||caps.data?.inference_parameters?.includes('temperature');
function send(){return a.act(async()=>{
  if(tail){const state=await api(`/tasks/${tail}/conversation`);if(!state.can_continue){Q(n=>n+1);throw Error('会话不可续接，请开始新对话；未发送问题。')}}
  const r=await submit('/tasks',{target_id:target,input,session_mode:conversation,...(real&&budget?{timeout_ms:Number(budget)}:{}),...(pv?{prompt_version_id:pv}:{}),
    metric_version_ids:mode==='score'?selected:[],config:{...(prompt?{system_prompt:prompt}:{}),...(temp?{inference:{temperature:Number(temp)}}:{})},
    ...(tail&&conversation==='multi'?{previous_run_id:tail}:{})});J(r.id);I('');
},'')}
function showReply(r:Reply){return <article key={r.id} className={"bench-reply "+(r.id===last?.id?"is-current":"")}>
  <small>{r.conversationMode==='single'?'独立单轮':'多轮会话'} · 第 {r.turn?.turn_id??'未知'} 轮 · {sourceText(r.turn?.source||'来源未知')} · {label(r.turn?.execution||'unknown')}</small>
  <p className="bench-question">{r.input}</p>
  {r.turn?.extensions?.xiyue?.speech?.reason==='standby'?<p className="muted">已按业务进入待机，本轮不产生回复或语音。</p>:r.turn?.output!=null?<p className="bench-output">{r.turn.output}</p>:<p className="muted">{r.turn?.error?.message??'没有可确认的输出'}</p>}
<div className="actions round-actions"><Button disabled={!r.turn?.id} onClick={()=>TraceId(r.turn.id)}>查看调用链</Button><Button onClick={()=>{SelectReply(r.id);Panel('score')}}>评分详情</Button><Button onClick={()=>{SelectReply(r.id);Panel('save')}}>保存用例</Button><FailureCapture resultId={r.resultId} assessment={r.assessment} execution={r.turn?.execution}/></div>
</article>}
return <>
  {evaluationMode&&<p className="muted">{evaluationMode==='model'?'仅测试模型回答和已支持的推理能力；不执行产品业务。':'测试正常服务的完整业务链路，可能实际播报和控制硬件；只显示真实采集证据，不从回复推测执行结果。'}</p>}
  {pendingTarget&&<div className="notice"><p>此页面保留了其他对象的会话与结果。是否结束旧会话并切换到所选对象？</p><div className="actions"><Button disabled={active||a.busy} onClick={()=>a.act(async()=>{await boundary();T(pendingTarget);P('');PV('');K('');setBudget('');PendingTarget('')},'已切换对象；下一题使用新会话')}>结束旧会话并切换对象</Button><Button disabled={active||a.busy} onClick={()=>PendingTarget('')}>保留当前对象</Button></div></div>}
  <div className="bench-tools">
    <div className="bench-options">
    <fieldset className="bench-mode" disabled={active||a.busy}><legend className="sr-only">测试轮数</legend>{[['single','单轮'],['multi','多轮']].map(([v,n])=><label key={v}><input type="radio" name="conversation" checked={conversation===v} onChange={()=>a.act(()=>boundary(v),'已切换模式；下一题使用新会话')}/><span>{n}</span></label>)}</fieldset>
    <fieldset className="bench-mode" disabled={active}><legend className="sr-only">执行方式</legend>
      {([['debug','只看回答'],['score','回答并评分']] as const).map(([value,title])=><label key={value}>
        <input type="radio" name="bench-mode" value={value} checked={mode===value} onChange={()=>G(value)}/><span>{title}</span>
      </label>)}
    </fieldset>
    </div>
    <div className="bench-commands">
      <Button disabled={active} onClick={()=>go('tasks/new/'+target)}>数据集评测</Button>
      <Button disabled={!last||active||a.busy} onClick={()=>a.act(()=>boundary(),'已开始新对话；先前结果仍可查看')}><RotateCcw size={14} aria-hidden="true"/>新对话</Button>
      <Button variant="primary" disabled={!!hint||a.busy} aria-describedby="bench-send-hint" onClick={send}><Play size={14} aria-hidden="true"/>发送评测</Button>
    </div>
  </div>
  <div className="bench">
    <section aria-label="测试配置"><h2 className="bench-panel-heading">测试配置</h2><div className="bench-body">
      <Notice text={opts.error||caps.error||(!panel?a.message:'')}/>
      {caps.error&&<Button onClick={()=>jump('connections')}>检查接入配置与授权</Button>}
      {!opts.loading&&!opts.error&&!targets.length&&<Empty action={<Button onClick={()=>jump(evaluationMode?'connections':'projects/targets')}>去添加被测对象</Button>}>还没有被测对象。</Empty>}
      {!!targets.length&&<Pick title="被测对象" list={targets} value={target} disabled={frozen} onChange={v=>{T(v);P('');PV('');K('');setBudget('')}}/>}
      {caps.data&&<p className="bench-meta">{sourceText(caps.data.source)} · {caps.data.mode==='business'?'使用固定业务配置':caps.data.isolated_sessions?'可连续对话':'不支持续问'}</p>}
      {mode==='score'&&<div className="bench-rules">
        <h3>评分标准</h3>
        {rules.length>0&&<Pick title="规则评分标准" value={metric} onChange={M} list={rules}/>}
        {judges.length>0&&<Pick title="AI 评分标准" value={ai} onChange={A} list={judges}/>}
        {!opts.loading&&!opts.error&&!opts.data.metrics.length&&<p>尚无评分标准。可在下方创建，或<Button disabled={active} variant="ghost" onClick={()=>jump('metrics')}>前往评分标准</Button>。</p>}
        {judge.error?<Notice text={judge.error}/>:!judge.loading&&!judge.data?.authorized&&<p className="bench-meta">规则评分不需要模型。使用 AI 评分前，请<Button disabled={active} variant="ghost" onClick={()=>jump('judge-models')}>配置评分模型</Button>。</p>}
        {opts.data.metrics.length>1&&<details><summary>选择更多评分标准</summary>{opts.data.metrics.filter(x=>x.id!==metric&&x.id!==ai).map(x=><label className="check" key={x.id}><input type="checkbox" checked={extras.includes(x.id)} onChange={e=>Extras(e.target.checked?[...extras,x.id]:extras.filter(id=>id!==x.id))}/>{x.name}</label>)}</details>}
        <details><summary>新建文本包含指标</summary>
          <Field title="应包含文本"><input value={rule} onChange={e=>H(e.target.value)}/></Field>
          <Button disabled={!rule||a.busy} onClick={()=>a.act(async()=>{const v=await api('/metrics',{name:rule.slice(0,120),rule:{kind:'contains',value:rule}});M(v.id);H('');R(x=>x+1)})}>创建指标</Button>
        </details>
        <details><summary>新建 AI 裁判指标</summary><p className="muted">未配置已授权的评分模型时，只记录原因，不生成分数。</p>
          <Field title="评分标准"><textarea maxLength={1000} value={criteria} onChange={e=>C(e.target.value)}/></Field>
          <Field title="通过阈值（0–1）"><input type="number" min="0" max="1" step="0.01" value={threshold} onChange={e=>F(e.target.value)}/></Field>
          <Button disabled={a.busy||!criteria.trim()||!threshold||!(Number(threshold)>=0&&Number(threshold)<=1)} onClick={()=>a.act(async()=>{const v=await api('/metrics',{name:criteria.trim().slice(0,120),rule:{kind:'ai_geval',value:criteria.trim(),threshold:Number(threshold)}});A(v.id);C('');R(x=>x+1)})}>创建 AI 指标</Button>
        </details>
      </div>}
      {caps.data?.actual_version&&<details><summary>实际运行模型与推理配置</summary><Json data={caps.data.actual_version}/></details>}
      {evaluationMode==='business'&&caps.data&&<details><summary>实际支持的业务能力</summary><Json data={caps.data}/><p>具体覆盖节点以本轮 Trace 为准；未提供的记忆、灯光节点不会补造。</p></details>}
      {advanced&&<details className="bench-advanced"><summary>高级配置</summary>
        {real&&<Field title="单轮超时（毫秒）"><input type="number" min="1" step="1" placeholder={String(caps.data.suggested_timeout_ms??1000)} value={budget} disabled={frozen} onChange={e=>setBudget(e.target.value)}/></Field>}
        {caps.data.system_prompt&&prompts.data.length>0&&<Pick title="测试 Prompt 版本" list={prompts.data} value={pv} disabled={frozen} onChange={x=>{PV(x);P('')}}/>}
        {caps.data.system_prompt&&!pv&&<Field title="回答要求（选填）"><textarea rows={3} placeholder="例如：请用一句话回答。" disabled={frozen} value={prompt} onChange={e=>P(e.target.value)}/></Field>}
        {caps.data.inference_parameters?.includes('temperature')&&<Field title="Temperature"><input type="number" step="0.1" disabled={frozen} value={temp} onChange={e=>K(e.target.value)}/></Field>}
      </details>}
    </div></section>
    <section className="chat" aria-label="测试内容"><h2 className="bench-panel-heading">测试内容</h2><div className="bench-body">
      <Field title="测试输入"><textarea ref={composer} aria-label="测试输入" rows={3} value={input} onChange={e=>I(e.target.value)} placeholder={tail?'继续上一轮对话…':'输入想测试的问题…'}/></Field>
      <small id="bench-send-hint" className="bench-hint">{hint}</small>
      {active&&<><Button disabled={a.busy} onClick={()=>a.act(()=>api(`/tasks/${rid}/control/stop`,{}),'已请求停止；等待当前操作安全结束和资源回收。')}>停止评测</Button><Notice text={pollError||'任务已提交，正在查询结果…'}/>{pollError&&<Button onClick={()=>Q(x=>x+1)}>重新查询（不重发）</Button>}</>}
      <div className="bench-block"><h3>实际回答</h3>
        {replies.length>1&&<details><summary>历史评测结果（{replies.length-1}）</summary>{replies.filter(r=>r.id!==last?.id).map(showReply)}</details>}
        {last?showReply(last):<p className="bench-placeholder">{active?'等待本轮回答…':'发送问题后，回答会显示在这里。'}</p>}
      </div>
    </div></section>
    <section aria-label="评测结果"><h2 className="bench-panel-heading">评测结果</h2><div className="bench-body">
      {!last?<p className="bench-placeholder">尚无本轮结果</p>:<>
        <strong>{label(last.assessment)}</strong>
        <p className="bench-meta">第 {last.turn?.turn_id??'未知'} 轮 · 耗时 {durationText(last.turn?.duration_ms)} · {evidenceText(last.turn?.evidence)}</p>
        <ScoreList scores={last.turn?.scores||[]}/>
        <RuntimeStats spans={last.spans} turn={last.turn}/>
        {last.turn?.source==='real'&&<details><summary>Token 与设备统计（仅显示已采集值）</summary><Json data={last.turn.extensions}/><p>缺失的 Token、Prefill 或节点耗时表示未采集，不按 0 统计。</p></details>}
        {mode==='score'&&<Button disabled={!selected.length||a.busy||active||last.turn?.execution!=='succeeded'||last.turn?.output==null} onClick={()=>a.act(async()=>{for(const id of selected)await api(`/tasks/${last.id}/scores`,{metric_version_id:id});const v=await readReply(last.id);U(old=>old.map(r=>r.id===v.id?v:r))},'已按已有回复评分，未重新执行')}>补充评分</Button>}
        <div className="bench-block"><details><summary>运行步骤（{last.spans.length}）</summary>
          {last.spans.length?<><ol className="bench-steps">{last.spans.map(s=><li key={s.id}><span>{s.name} · {label(s.state)}</span><small>{durationText(s.duration_ms)}</small></li>)}</ol><details><summary>节点原始记录</summary><Json data={last.spans}/></details></>:<p>未提供节点，不推断是否执行。</p>}
        </details>{last.turn?.id&&<Button onClick={()=>TraceId(last.turn.id)}>查看本轮链路</Button>}</div>
        <div className="actions"><Button onClick={()=>Panel('save')}>保存本轮用例</Button><Button variant="ghost" onClick={()=>go('tasks/'+last.id)}>查看任务 →</Button></div>
      </>}
    </div></section>
  </div>
{traceId&&<TraceDrawer id={traceId} onClose={()=>TraceId('')}/>}
{panel&&last&&<Overlay title={panel==='score'?'本轮评分详情':'保存为测试用例'} onClose={()=>{if(!a.busy)Panel('')}}>{panel==='score'?<><ScoreList scores={last.turn?.scores||[]}/><Button disabled={!selected.length||a.busy||active||last.turn?.execution!=='succeeded'||last.turn?.output==null} onClick={()=>a.act(async()=>{for(const id of selected)await api(`/tasks/${last.id}/scores`,{metric_version_id:id});const v=await readReply(last.id);U(old=>old.map(r=>r.id===v.id?v:r))},'已评分；未重发问题')}>按所选指标补充评分</Button></>:<><p className="muted">保留必要前置问题，不将实际回答填为参考答案。</p>        
          {!opts.data.datasets.length?<p>还没有数据集。<Button disabled={active} onClick={()=>jump('datasets')}>去创建数据集</Button></p>:<>
            <Pick title="保存至数据集" list={opts.data.datasets} value={ds} onChange={D}/>
            <Field title="用例名称"><input value={caseName} onChange={e=>N(e.target.value)}/></Field>
            <Button disabled={!ds||!caseName.trim()||a.busy} onClick={()=>a.act(async()=>{await api(`/tasks/${last.id}/save-case`,{dataset_id:ds,name:caseName});N('')},'已保存为新数据集版本')}>保存为用例</Button>
            {(!ds||!caseName.trim())&&<p className="bench-meta">选择数据集并填写用例名称后即可保存。</p>}
          </>}
        </>}<Notice text={a.message}/></Overlay>}
</>}
