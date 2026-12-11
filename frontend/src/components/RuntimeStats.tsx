import {durationText} from './runText';
export default function RuntimeStats({spans,turn}:{spans:any[],turn:any}){
 if(turn?.source!=='real')return null;
 const llm=spans.find(s=>s.name==='xy.llm.generate'),detail=llm?.detail||{},x=turn.extensions?.xiyue||{};
 const audio=spans.filter(s=>/tts|audio/.test(s.name));
 const speech=x.speech, states:Record<string,string>={completed:'软件播放流程已完成',failed:'语音输出失败',unknown:'语音输出未确认',not_applicable:'本轮不产生语音'};
 return <><dl className="connection-facts"><dt>Token</dt><dd>{detail.sdk_tokens??'未采集'}{detail.sdk_tokens!=null&&'（SDK 原始计数）'}</dd><dt>Prefill Token</dt><dd>{detail.sdk_prefill_tokens??detail.prefill_tokens??'未采集'}</dd><dt>模型节点耗时</dt><dd>{durationText(llm?.duration_ms)}</dd><dt>首块耗时</dt><dd>{durationText(detail.first_chunk_ms)}</dd><dt>SDK 生成耗时</dt><dd>{durationText(detail.sdk_generate_ms)}</dd><dt>设备总耗时</dt><dd>{durationText(x.device_duration_ms)}</dd>
 {speech&&<><dt>语音输出</dt><dd>{states[speech.status]??'未采集'}{speech.reason==='standby'?'（正常待机分支）':speech.reason==='model_only'?'（仅模型评测）':''}</dd><dt>完成播放片段</dt><dd>{speech.completed_segments} / {speech.segments}</dd><dt>扬声器实际听感</dt><dd>未验证；播放程序回执不代表已被人听见</dd><dt>本轮资源</dt><dd>{x.resource_state==='released'?'已释放':x.resource_state==='recovering'?'恢复中':'尚未确认释放'}</dd></>}
 </dl>{audio.length>0&&<details><summary>TTS 与播放节点</summary>{audio.map((s,i)=><p key={s.span_id||i}>{s.name} · {s.state} · {durationText(s.duration_ms)}</p>)}</details>}</>;
}
