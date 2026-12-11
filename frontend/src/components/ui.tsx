import type {ButtonHTMLAttributes,ReactNode} from 'react';import {Slot} from '@radix-ui/react-slot';import {cva} from 'class-variance-authority';import {Inbox} from 'lucide-react';import type {Item} from '../client';
const variants=cva('btn',{variants:{variant:{primary:'primary',outline:'btn-outline',ghost:'ghost'}},defaultVariants:{variant:'outline'}});
export function Button({variant,asChild,className='',...props}:ButtonHTMLAttributes<HTMLButtonElement>&{variant?:'primary'|'outline'|'ghost',asChild?:boolean}){const C=asChild?Slot:'button';return <C className={variants({variant,className})} {...props}/>}
export function Empty({children,action}:{children:ReactNode,action?:ReactNode}){return <div className="empty"><Inbox size={24}/><p>{children}</p>{action}</div>}
export function Field({title,children}:{title:string,children:ReactNode}){return <label className="field"><span>{title}</span>{children}</label>}
export function Pick({title,list,value,onChange,empty='请选择',disabled=false}:{title:string,list:Item[],value:string,onChange:(v:string)=>void,empty?:string,disabled?:boolean}){return <Field title={title}><select aria-label={title} value={value} onChange={e=>onChange(e.target.value)} disabled={disabled}><option value="">{empty}</option>{list.map(i=><option key={i.id} value={i.id}>{i.name}</option>)}</select></Field>}
export function Notice({text}:{text?:string}){return text?<p className="notice" role="status">{text}</p>:null}
export function Json({data}:{data:unknown}){return <pre>{JSON.stringify(data,null,2)}</pre>}
