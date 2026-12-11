import {useState} from 'react';
import {useApi,useAction} from '../client';
import {Button,Field,Notice} from './ui';
import Overlay from './Overlay';

export default function FailureCapture({resultId,assessment,execution,terminal=true}:{resultId:string,assessment:string,execution:string,terminal?:boolean}) {
 const api=useApi(),a=useAction(),[open,O]=useState(false),[reason,R]=useState(''),[saved,S]=useState(false);
 const automatic=assessment==='failed'&&execution==='succeeded';
 return <><Button disabled={!resultId||!terminal||saved} onClick={()=>O(true)}>{saved?'已存入失败案例':automatic?'保存失败案例':'标记问题'}</Button>{open&&<Overlay title="保存失败案例" onClose={()=>{if(!a.busy&&(!reason||confirm('放弃尚未保存的问题说明？')))O(false)}}>
  <p>{automatic?'来源：自动评分失败。':'来源：人工标记。原始评分保持不变。'} 原始回答与调用链会一同保留。</p>
  <Field title="问题或失败原因"><textarea rows={3} maxLength={2000} value={reason} onChange={e=>R(e.target.value)}/></Field>
  <div className="actions"><Button variant="primary" disabled={a.busy||(!automatic&&!reason.trim())} onClick={()=>a.act(async()=>{await api('/failures',{result_id:resultId,source:automatic?'scoring':'manual',reason});S(true);O(false)},'已保存到失败案例库')}>确认保存失败案例</Button></div><Notice text={a.message}/>
 </Overlay>}<Notice text={!open?a.message:''}/></>
}
