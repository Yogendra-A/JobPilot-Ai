import { type FormEvent, type ReactNode, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api, json, type Page, type Resume } from './api'
import { Button, ErrorNotice, Modal, label } from './ui'

export const statuses=['SHORTLISTED','PREPARING','APPLIED','APPLICATION_ACKNOWLEDGED','ASSESSMENT','INTERVIEW','OFFER','ACCEPTED','REJECTED','WITHDRAWN','ON_HOLD','NO_RESPONSE']
export const stageKinds=['online_assessment','coding_test','take_home','ai_interview','technical_interview','system_design','hr_interview','hiring_manager','final_interview','other']
export const groups=[
  {name:'Shortlist',statuses:['SHORTLISTED','PREPARING']},
  {name:'Submitted',statuses:['APPLIED','APPLICATION_ACKNOWLEDGED','NO_RESPONSE']},
  {name:'Recruitment',statuses:['ASSESSMENT','INTERVIEW']},
  {name:'Offers',statuses:['OFFER','ACCEPTED']},
  {name:'On hold or closed',statuses:['ON_HOLD','REJECTED','WITHDRAWN']},
]
export type Item={id:number;company:string;title:string;source:string;job_id:number|null;status:string;allowed_statuses:string[];application_date:string|null;
  revision:number;archived:boolean;location?:string;application_url?:string;priority:string;resume_snapshot?:{id:number;name:string;version:number;version_label?:string};records?:Child[];
  submission_snapshot?:{company:string;title:string;application_date:string;resume_snapshot?:{name:string;version:number};application_url?:string;draft_versions?:{draft_id:number;version:number}[]};
  [key:string]:unknown}
export type Child={id:number;kind:string;payload:Record<string,unknown>}
export type Event={id:number;kind:string;recorded_at:string;occurred_on:string|null;previous_status:string|null;new_status:string|null;notes:string|null;references:Record<string,unknown>}
export type Task={application_id:number;company:string;title:string;kind:string;due:string|null;overdue:boolean;name:string;priority:string;timezone:string;record_id:number|null}
export type Rate={count:number;denominator:number;rate:number|null;uncaptured?:number}
export type Statistics={timezone:string;submitted:number;preparing:number;active:number;assessments_pending:number;interviews_scheduled:number;offers:number;rejections:number;
  upcoming_deadlines:number;overdue_followups:number;by_week:Record<string,number>;by_month:Record<string,number>;by_source:Record<string,number>;by_role:Record<string,number>;
  by_location:Record<string,number>;response:Rate;interview:Rate;response_time:{samples:number;average_days:number|null}}
export const trackerStats=['tracker','stats']
export const trackerRoot='/applications'
export const show=(value:unknown)=>typeof value==='string'||typeof value==='number'?String(value):''
export function dateDisplay(value:unknown, zone:string) {
  const text=show(value)
  if(!text||text.length===10)return text
  const date=new Date(text)
  return Number.isNaN(date.valueOf())?text:new Intl.DateTimeFormat('en-IN',{dateStyle:'medium',timeStyle:'short',timeZone:zone}).format(date)
}
export function Field({name,title,value,type='text',required=false,placeholder}:{name:string;title?:string;value?:unknown;type?:string;required?:boolean;placeholder?:string}) {
  return <label className={'field '+(type==='textarea'?'wide':'')}><span>{title||label(name)}</span>{type==='textarea'?
    <textarea name={name} rows={3} defaultValue={show(value)} required={required} maxLength={20000}/>:
    <input name={name} type={type} defaultValue={show(value)} required={required} placeholder={placeholder} min={type==='number'?1:undefined}/>}</label>
}
export function Choice({name,title,options,value,blank}:{name:string;title:string;options:string[]|[string,string][];value?:unknown;blank?:string}) {
  return <label className="field"><span>{title}</span><select name={name} defaultValue={show(value)} required={!blank}>
    {blank&&<option value="">{blank}</option>}{options.map(option=>{const [id,text]=typeof option==='string'?[option,label(option)]:option;return <option key={id} value={id}>{text}</option>})}</select></label>
}
export const DeadlineField=({name,title,value}:{name:string;title?:string;value?:unknown})=>
  <Field name={name} title={title} value={value} placeholder="YYYY-MM-DD or ISO timestamp with offset"/>
export function Check({name,children}:{name:string;children:ReactNode}) {
  return <label className="field-check"><input name={name} type="checkbox"/>{children}</label>
}
export function formValues(form:HTMLFormElement) {
  const values:Record<string,unknown>={}
  for(const [key,input] of new FormData(form)) {
    const value=String(input).trim()
    values[key]=key.startsWith('confirm_')||['allow_duplicate','clear_submission'].includes(key)?value==='on':
      !value?null:['resume_id','duration_minutes'].includes(key)?Number(value):value
  }
  return values
}
export function ResumeChoice({value}:{value?:number}) {
  const resumes=useQuery({queryKey:['resumes'],queryFn:()=>api<Page<Resume>>('/resumes')})
  if(resumes.isPending)return <p className="muted">Loading resume versions…</p>
  if(resumes.isError)return <ErrorNotice error={resumes.error}/>
  const options=(resumes.data?.items||[]).map((item):[string,string]=>[String(item.id),item.name+(item.version_label?' · '+item.version_label:' · #'+item.id)])
  if(value&&!options.some(([id])=>id===String(value)))options.push([String(value),'Removed resume #'+value])
  return <Choice name="resume_id" title="Resume version" value={value} blank="None or catalog recommendation" options={options}/>
}
export function ApplicationForm({item,job,onClose,onSaved}:{item?:Item;job?:number;onClose:()=>void;onSaved:(item:Item)=>void}) {
  const jobData=useQuery({queryKey:['tracker','catalog',job],enabled:!!job&&!item, queryFn:()=>api<{title:string;company:string}>('/jobs/'+job)})
  const [status,setStatus]=useState('SHORTLISTED')
  const mutation=useMutation({mutationFn:(values:Record<string,unknown>)=>api<Item>(trackerRoot+(item?'/'+item.id:''),json(item?'PATCH':'POST',values)),onSuccess:onSaved})
  function send(event:FormEvent<HTMLFormElement>){
    event.preventDefault()
    const data=formValues(event.currentTarget)
    if(job&&!item)for(const key of Object.keys(data))if(data[key]==null)delete data[key]
    if(item&&data.resume_id===item.resume_snapshot?.id)delete data.resume_id
    mutation.mutate(item?{...data,revision:item.revision}:{...data,job_id:job||null,status})
  }
  return <Modal title={item?'Edit application':job?'Track catalog job':'New application'} onClose={onClose}><form className="dialog-body" onSubmit={send}>
    {job&&!item&&<p>{jobData.isPending?'Loading catalog job…':jobData.data?jobData.data.title+' · '+jobData.data.company:'Catalog job #'+job}</p>}
    <ErrorNotice error={jobData.error||mutation.error}/>
    <div className="form-grid">
      <Field name="company" value={item?.company||jobData.data?.company} required={!job} />
      <Field name="title" title="Job title" value={item?.title||jobData.data?.title} required={!job}/>
      <Field name="source" value={item?.source} required={!job} placeholder="LinkedIn, Wellfound, referral…"/>
      <Field name="location" value={item?.location}/><Field name="application_url" title="Application URL" type="url" value={item?.application_url}/>
      <Choice name="priority" title="Priority" value={item?.priority||'normal'} options={['low','normal','high']}/>
      <ResumeChoice value={item?.resume_snapshot?.id}/>
      {!item&&<label className="field"><span>Initial status</span><select value={status} onChange={event=>setStatus(event.target.value)}>{statuses.map(value=><option key={value} value={value}>{label(value)}</option>)}</select></label>}
      {!item&&!['SHORTLISTED','PREPARING'].includes(status)&&<>
        <Field name="application_date" title="Submission date" type="date" required={!['ON_HOLD','WITHDRAWN'].includes(status)}/>
        <Check name="confirm_submission">I confirm any submission date reflects an application I submitted.</Check>
      </>}
      <Field name="role_category" value={item?.role_category}/><Field name="work_mode" value={item?.work_mode}/>
      <Field name="employment_type" value={item?.employment_type}/><Field name="compensation" value={item?.compensation}/>
      <DeadlineField name="application_deadline" value={item?.application_deadline}/><Field name="next_action" value={item?.next_action}/>
      <DeadlineField name="next_action_deadline" value={item?.next_action_deadline}/>
      <Field name="description" type="textarea" value={item?.description}/><Field name="notes" type="textarea" value={item?.notes}/>
    </div>
    {!item&&<Check name="allow_duplicate">Create a separate application even if a possible duplicate exists</Check>}
    <div className="form-actions"><Button onClick={onClose}>Cancel</Button><Button type="submit" kind="primary" disabled={mutation.isPending||!!(job&&!item&&jobData.isPending)}>{mutation.isPending?'Saving…':'Save application'}</Button></div>
  </form></Modal>
}
export function TransitionForm({item,onClose,onSaved,initial}:{item:Item;onClose:()=>void;onSaved:()=>void;initial?:string}) {
  const [correction,setCorrection]=useState(false)
  const [next,setNext]=useState(initial||'')
  const mutation=useMutation({mutationFn:(value:Record<string,unknown>)=>api(trackerRoot+'/'+item.id+'/transition',json('POST',value)),onSuccess:onSaved})
  return <Modal title="Record status change" onClose={onClose}><form className="dialog-body" onSubmit={event=>{event.preventDefault();mutation.mutate({...formValues(event.currentTarget),revision:item.revision,status:next,correction})}}>
    <ErrorNotice error={mutation.error}/>
    <label className="field-check"><input type="checkbox" checked={correction} onChange={event=>{setCorrection(event.target.checked);setNext('')}}/> Correct a previous record</label>
    <div className="form-grid">
      <label className="field"><span>New status</span><select required value={next} onChange={event=>setNext(event.target.value)}><option value="">Choose status</option>
        {(correction?statuses:item.allowed_statuses).map(value=><option value={value} key={value}>{label(value)}</option>)}</select></label>
      <Field name="occurred_on" title="Event date, if known" type="date"/>
      {next&&(!item.application_date||correction)&&!['SHORTLISTED','PREPARING'].includes(next)&&<>
        <Field name="application_date" title="Submission date" value={item.application_date} type="date" required={!item.application_date&&!['ON_HOLD','WITHDRAWN'].includes(next)}/>
        <Check name="confirm_submission">I confirm the recorded submission actually happened.</Check>
      </>}
      {item.application_date&&correction&&<Check name="clear_submission">Remove the recorded submission date</Check>}
      <Field name="notes" title={correction?'Correction reason':'Event notes'} type="textarea" required={correction}/>
    </div>
    <div className="form-actions"><Button onClick={onClose}>Cancel</Button><Button type="submit" kind="primary" disabled={!next||mutation.isPending}>Record change</Button></div>
  </form></Modal>
}
