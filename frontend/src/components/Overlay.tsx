import {useEffect,useRef,type ReactNode} from 'react';
import {X} from 'lucide-react';
import {Button} from './ui';

export default function Overlay({title,onClose,children,drawer=false}:{title:string,onClose:()=>void,children:ReactNode,drawer?:boolean}) {
 const ref=useRef<HTMLDialogElement>(null),close=useRef(onClose);close.current=onClose;
 useEffect(()=>{const d=ref.current!,previous=document.activeElement as HTMLElement|null;d.showModal();const cancel=(e:Event)=>{e.preventDefault();close.current()};d.addEventListener('cancel',cancel);return()=>{d.removeEventListener('cancel',cancel);d.close();previous?.focus()}},[]);
 return <dialog ref={ref} className={drawer?'ux-overlay ux-drawer':'ux-overlay'} aria-label={title} onClick={e=>{if(e.target===ref.current){const r=ref.current.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)onClose()}}}>
  <header className="ux-overlay-header"><h2>{title}</h2><Button variant="ghost" aria-label={'关闭'+title} onClick={onClose}><X size={18}/></Button></header><div className="ux-overlay-body">{children}</div>
 </dialog>
}
