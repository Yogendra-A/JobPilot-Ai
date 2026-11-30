import { useEffect, useRef, type ReactNode, type ButtonHTMLAttributes } from 'react'
import { AlertCircle, ArrowLeft, ArrowRight, LoaderCircle, X } from 'lucide-react'
import { safeUrl } from './api'

export function label(value?:string|null) {
  if(value==null || value==='') return '—'
  const text=value.replaceAll('_',' ').replaceAll('-',' ').toLowerCase()
  return text.charAt(0).toUpperCase()+text.slice(1)
}
export function dateText(value?:string|null, time=false) {
  if(!value) return '—'
  const date=new Date(value)
  return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat('en-IN',time?{dateStyle:'medium',timeStyle:'short'}:{day:'numeric',month:'short',year:'numeric'}).format(date)
}
export function Badge({value}:{value?:string|null}) {
  const tone=['open','eligible','connected','completed','parsed','confirmed','aligned','pass','active'].includes(value?.toLowerCase()||'')?'good':
    ['ineligible','closed','failed','fail','mismatch','not_found'].includes(value?.toLowerCase()||'')?'bad':
    ['needs_review','review','unknown','stale','partial','degraded','parsed_with_warnings','likely-evergreen','queued','running'].includes(value?.toLowerCase()||'')?'warn':'neutral'
  return <span className={'badge '+tone}><span />{label(value)}</span>
}
export function Button({children,kind='secondary',className='',...props}:ButtonHTMLAttributes<HTMLButtonElement>&{kind?:'primary'|'secondary'|'ghost'|'danger'}) {
  return <button type="button" className={'btn '+kind+' '+className} {...props}>{children}</button>
}
export function PageHeader({title,description,actions}:{title:string;description?:string;actions?:ReactNode}) {
  return <header className="page-header"><div><h1>{title}</h1>{description&&<p>{description}</p>}</div>{actions&&<div className="actions">{actions}</div>}</header>
}
export function Panel({title,aside,children,className=''}:{title?:string;aside?:ReactNode;children:ReactNode;className?:string}) {
  return <section className={'panel '+className}>{(title||aside)&&<div className="panel-head">{title&&<h2>{title}</h2>}{aside}</div>}{children}</section>
}
export function Loading({text='Loading…'}:{text?:string}) {return <div className="state" role="status"><LoaderCircle className="spin" size={19}/>{text}</div>}
export function ErrorNotice({error,retry}:{error:unknown;retry?:()=>void}) {
  if(!error) return null
  return <div role="alert" className="notice error"><AlertCircle size={17}/><span>{error instanceof Error?error.message:'The request could not be completed.'}</span>{retry&&<Button kind="ghost" onClick={retry}>Retry</Button>}</div>
}
export function Empty({title,children}:{title:string;children?:ReactNode}) {return <div className="empty"><strong>{title}</strong>{children&&<div>{children}</div>}</div>}
export function Pagination({total,offset,limit,onChange}:{total:number;offset:number;limit:number;onChange:(next:number)=>void}) {
  return <div className="pagination"><span>{total?offset+1:0}–{Math.min(offset+limit,total)} of {total}</span><div className="actions">
    <Button disabled={!offset} onClick={()=>onChange(Math.max(0,offset-limit))}><ArrowLeft size={15}/> Previous</Button>
    <Button disabled={offset+limit>=total} onClick={()=>onChange(offset+limit)}>Next <ArrowRight size={15}/></Button>
  </div></div>
}
export function Modal({title,onClose,children}:{title:string;onClose:()=>void;children:ReactNode}) {
  const ref=useRef<HTMLDialogElement>(null)
  useEffect(()=>{const dialog=ref.current; dialog?.showModal(); return ()=>{dialog?.close()}},[])
  return <dialog ref={ref} onCancel={event=>{event.preventDefault();onClose()}} aria-label={title} className="dialog">
    <div className="dialog-head"><h2>{title}</h2><Button kind="ghost" aria-label="Close dialog" onClick={onClose}><X size={19}/></Button></div>{children}
  </dialog>
}
export function ExternalLink({url,children='Open application'}:{url?:string|null;children?:ReactNode}) {
  const valid=safeUrl(url)
  return valid?<a className="btn secondary" href={valid} target="_blank" rel="noopener noreferrer">{children}</a>:null
}
export function SelectField({name,value,options,onChange,empty='All'}:{name:string;value:string;options:(string|[string,string])[];onChange:(value:string)=>void;empty?:string}) {
  return <label className="field"><span>{name}</span><select value={value} onChange={event=>onChange(event.target.value)}>
    {empty&&<option value="">{empty}</option>}{options.map(option=>{const [id,text]=typeof option==='string'?[option,label(option)]:option;return <option key={id} value={id}>{text}</option>})}
  </select></label>
}

