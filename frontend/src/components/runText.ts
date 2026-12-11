/** Absence of observed evidence is not an execution or quality failure. */
export const evidenceText=(value:string|undefined)=>value==='unavailable'?'未采集证据':value==='observed'?'已采集证据':value==='unknown'||!value?'证据未知':value;
export const durationText=(value:number|null|undefined)=>value==null?'未采集':value>0&&value<.1?`${(value*1000).toFixed(1)} μs`:`${value.toFixed(2)} ms`;
