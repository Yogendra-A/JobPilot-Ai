import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { api, json, type Job, type Page } from './api'
import { Badge, Button, Empty, ErrorNotice, ExternalLink, Loading, PageHeader, Panel, SelectField } from './ui'

type Entry={id:number;created_at:string;verification:string;score:number;factors:Record<string,number>;payload:Record<string,unknown>}
type Workspace={company:string;company_id:number;title:string;instructions:string[];application_url:string|null;contacts:Entry[];research:Entry[];suggestions:{url:string;query:string}[]}
const value=(data:Record<string,unknown>,key:string)=>typeof data[key]==='string'?String(data[key]):''
const types=['connection','recruiter','referral','manager','founder','email','followup','thanks']
const events=['identified','connection_sent','message_sent','email_sent','response_received','referral_offered','follow_up_due','follow_up_completed']
const contactFields=['name','employer','role','department','location','profile_url','email','source_url','source_title','excerpt','notes']
const companyFields=['employer','website','careers','profile_url','recruiting_page','recruiting_email','industry','size','source_url','source_title','excerpt','notes']

export function ResearchPage(){
  const [params,setParams]=useSearchParams()
  const id=Number(params.get('job'))
  const [offset,setOffset]=useState(0)
  const jobs=useQuery({queryKey:['research-jobs',offset],queryFn:()=>api<Page<Job>>('/jobs?limit=30&offset='+offset)})
  const options:[string,string][]=(jobs.data?.items||[]).map(job=>[String(job.id),job.company+' · '+job.title])
  if(id&&!options.some(([key])=>key===String(id)))options.unshift([String(id),'Catalog job #'+id])
  return <><PageHeader title="Recruiter Discovery" description="Review public hiring sources and prepare outreach locally."/>
    <Panel title="Research target"><div className="panel-body"><ErrorNotice error={jobs.error}/>
      <SelectField name="Stored job" value={id?String(id):''} options={options} empty="Choose a job" onChange={job=>setParams(job?{job}:{})}/>
      {jobs.data&&jobs.data.total>30&&<div className="actions"><Button disabled={!offset} onClick={()=>setOffset(offset-30)}>Previous jobs</Button><Button disabled={offset+30>=jobs.data.total} onClick={()=>setOffset(offset+30)}>More jobs</Button></div>}
    </div></Panel>{id?<ResearchJob key={id} id={id}/>:<Empty title="Select a catalog job"/>}</>
}

function ResearchJob({id}:{id:number}){
  const client=useQueryClient()
  const base='/research/jobs/'+id
  const query=useQuery({queryKey:['research',id],queryFn:()=>api<Workspace>(base+'/contacts')})
  const [active,setActive]=useState<number|null>(null)
  const [form,setForm]=useState('')
  const [finished,setFinished]=useState(false)
  const [providerMessage,setProviderMessage]=useState("")
  const mutation=useMutation({mutationFn:({path,data}:{path:string;data:object})=>api(path,json('POST',data)),
    onSuccess:()=>{setForm('');void client.invalidateQueries({queryKey:['research']})}})
  const freehire=useMutation({mutationFn:()=>api<{failures:number;error:string|null}>(base+'/freehire',json('POST')),
    onSuccess:result=>{setProviderMessage(result.failures?'Freehire lookup failed: '+result.error:'Freehire employer metadata saved.');void client.invalidateQueries({queryKey:['research']})}})
  if(query.isPending)return <Loading/>
  if(!query.data)return <ErrorNotice error={query.error}/>
  const data=query.data
  return <div className="detail-grid mt-3">
    <div className="stack"><Panel title={data.company+' · '+data.title}><div className="panel-body">
      <p>Contact provider: Manual public-source review</p><Button disabled={freehire.isPending} onClick={()=>freehire.mutate()}>{freehire.isPending?"Looking up employer…":"Look up Freehire employer"}</Button><ErrorNotice error={freehire.error}/>{providerMessage&&<p role="status">{providerMessage}</p>}
      <Button kind="primary" disabled={mutation.isPending} onClick={()=>mutation.mutate({path:base+'/discover',data:{}},{onSuccess:()=>setFinished(true)})}>Discover contacts</Button>
      {finished&&<p role="status">Research run recorded. Open a search link and review its sources.</p>}
      <h3 className="section-title">Search queries</h3><div className="stack">{data.suggestions.map(link=><ExternalLink key={link.url} url={link.url}>{link.query}</ExternalLink>)}</div>
      <h3 className="section-title">Application instructions</h3>{data.instructions.map((line,index)=><p key={index}>{line}</p>)}<ExternalLink url={data.application_url}/>
    </div></Panel><Panel title="Company evidence" aside={<Button onClick={()=>setForm('company')}>Add company source</Button>}><div className="panel-body">
      {!data.research.length&&<Empty title="No company sources recorded"/>}
      {data.research.map(item=><article className="subcard" key={item.id}><Badge value={value(item.payload,'verification')}/><p>{value(item.payload,'excerpt')}</p>{item.payload.recruiting_email!=null&&<p>Published employer inbox: {value(item.payload,'recruiting_email')}</p>}
        <ExternalLink url={value(item.payload,'source_url')}>Open source</ExternalLink><ExternalLink url={value(item.payload,'careers')}>Careers page</ExternalLink></article>)}
    </div></Panel></div>
    <div className="stack"><Panel title="Contact candidates" aside={<Button onClick={()=>setForm('contact')}>Add contact evidence</Button>}><div className="panel-body">
      <ErrorNotice error={mutation.error}/>
      {!data.contacts.length&&<Empty title="No contacts recorded">Add a professional contact after locating a relevant public source.</Empty>}
      {data.contacts.map(item=><article key={item.id} className="subcard"><Button kind="ghost" onClick={()=>setActive(item.id)}>{value(item.payload,'name')} · {value(item.payload,'role')}</Button>
        <Badge value={item.verification}/><Badge value={value(item.payload,'approval')}/><span className="tag">{item.score}/100 relevance</span></article>)}
    </div></Panel>
    {active&&<ContactCard key={active} id={active} job={id}/>}</div>
    {form&&<Panel title={form==='contact'?'Add contact evidence':'Add company evidence'}><form className="panel-body form-grid" onSubmit={event=>{
      event.preventDefault()
      const data=Object.fromEntries([...new FormData(event.currentTarget)].filter(([,value])=>String(value).trim()).map(([key,value])=>[key,value==='on'?true:value]))
      mutation.mutate({path:form==='contact'?base+'/contacts':'/research/companies/'+query.data?.company_id,data})
    }}>
      {(form==='contact'?contactFields:companyFields).map(key=><label className="field" key={key}><span>{key.replaceAll('_',' ')}</span>
        {key==='excerpt'?<textarea name={key} required maxLength={2000}/>:<input name={key} defaultValue={key==='employer'?data.company:undefined}
          required={['name','employer','role','source_url'].includes(key)} type={key.endsWith('_url')?'url':key==='email'?'email':'text'}/>}</label>)}
      {(form==='contact'?[['published_email','Email published for recruiting or business use'],['vacancy_evidence','Excerpt explicitly links this contact to the vacancy']]:[['reviewed_identity','I verified this source belongs to the selected employer']]).map(([key,title])=>
        <label className="field-check" key={key}><input name={key} type="checkbox"/>{title}</label>)}
      <ErrorNotice error={mutation.error}/><div className="actions"><Button onClick={()=>setForm('')}>Cancel</Button><Button kind="primary" type="submit" disabled={mutation.isPending}>Save source</Button></div>
    </form></Panel>}
  </div>
}
export function ContactCard({id,job}:{id:number;job:number}){
  const client=useQueryClient()
  const path='/research/contacts/'+id
  const query=useQuery({queryKey:['research','contact',id],queryFn:()=>api<Entry&{history:Entry[]}>(path)})
  const versions=useQuery({queryKey:['research','drafts',id],queryFn:()=>api<(Entry&{stale:boolean})[]>(path+'/drafts')})
  const [material,setMaterial]=useState('connection')
  const [event,setEvent]=useState('identified')
  const [confirmed,setConfirmed]=useState(false)
  const [app,setApp]=useState('')
  const [draft,setDraft]=useState('')
  const [message,setMessage]=useState('')
  const [notes,setNotes]=useState('')
  const write=useMutation({mutationFn:({route,data}:{route:string;data:object})=>api<{text?:string}>(path+'/'+route,json('POST',data)),
    onSuccess:(result,args)=>{if(result.text)setDraft(result.text);else setMessage(args.route==='link'?'Linked to application.':'Contact history updated.')
      if(args.route==='outreach')setConfirmed(false)
      void client.invalidateQueries({queryKey:['research']});void client.invalidateQueries({queryKey:['tracker']})}})
  if(query.isPending)return <Loading/>
  if(!query.data)return <ErrorNotice error={query.error}/>
  const entry=query.data
  const payload=entry.payload
  const allowed=payload.approval==='approved'
  return <Panel title={value(payload,'name')}><div className="panel-body stack">
    <p>{value(payload,'role')} · {value(payload,'employer')}</p>
    <p>{value(payload,'excerpt')}</p><p className="muted">Recorded {entry.created_at.slice(0,10)} {value(payload,'verified_at')&&'· Reviewed '+value(payload,'verified_at').slice(0,10)}</p>
    <div className="actions"><ExternalLink url={value(payload,'source_url')}>{value(payload,'source_title')||'Open source'}</ExternalLink><ExternalLink url={value(payload,'profile_url')}>Professional profile</ExternalLink></div>
    <p>{entry.score}/100 relevance · {entry.verification}</p>
    <ul className="reason-list">{Object.entries(entry.factors).map(([factor,points])=><li key={factor}>{factor}: {points}</li>)}</ul>
    {Array.isArray(payload.possible_duplicates)&&!!payload.possible_duplicates.length&&<p className="notice warn">Possible duplicate IDs: {payload.possible_duplicates.join(', ')}</p>}
    {allowed&&payload.email!=null&&<p>Published professional email: {value(payload,'email')}</p>}
    <p className="muted">Employer affiliation alone does not establish responsibility for this vacancy.</p>
    <div className="actions"><Button disabled={write.isPending} onClick={()=>write.mutate({route:'approve',data:{confirmed_identity:true}})}>Confirm employer and contact</Button>
      <Button disabled={write.isPending} onClick={()=>write.mutate({route:'dismiss',data:{}})}>Dismiss</Button></div>
    <ErrorNotice error={versions.error}/>
    {!!versions.data?.length&&<div><h3 className="section-title">Saved outreach</h3>{versions.data.map(revision=><details className="subcard" key={revision.id}>
      <summary>Version {Number(revision.payload.version)} · {revision.created_at.slice(0,10)} {revision.stale?'· Stale evidence':''}</summary>
      <pre className="description">{value(revision.payload,'text')}</pre></details>)}</div>}
    <h3 className="section-title">Outreach history</h3>{entry.history.length?<ul className="reason-list">{entry.history.map(h=><li key={h.id}>{h.created_at.slice(0,10)} · {value(h.payload,'event').replaceAll('_',' ')} {value(h.payload,'notes')}</li>)}</ul>:<p>No outreach recorded.</p>}
    {Array.isArray(payload.application_ids)&&payload.application_ids.map(id=><Link key={id} to={'/tracker/'+id}>Application #{id}</Link>)}
    {allowed&&<>
      <label className="field"><span>Matching application ID</span><input type="number" min="1" value={app} onChange={e=>setApp(e.target.value)}/></label>
      <Button disabled={!app||write.isPending} onClick={()=>write.mutate({route:'link',data:{application_id:Number(app)}})}>Save to application</Button>
      <SelectField name="Outreach draft type" value={material} empty="" options={types} onChange={setMaterial}/>
      <Button disabled={write.isPending} onClick={()=>write.mutate({route:'draft',data:{material}})}>Prepare outreach</Button>
      {draft&&<label className="field"><span>Local outreach draft</span><textarea rows={6} value={draft} onChange={e=>setDraft(e.target.value)}/><Button onClick={()=>void navigator.clipboard.writeText(draft).then(()=>setMessage("Copied locally."),()=>setMessage("Clipboard unavailable. Select and copy the draft."))}>Copy draft</Button><Button disabled={write.isPending} onClick={()=>write.mutate({route:"drafts",data:{text:draft,material}})}>Save outreach version</Button></label>}
      <SelectField name="Manual outreach event" value={event} empty="" options={events} onChange={setEvent}/>
      <label className="field"><span>Event notes</span><textarea value={notes} onChange={e=>setNotes(e.target.value)}/></label>
      <label className="field-check"><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/> I confirm this event occurred.</label>
      <Button disabled={!confirmed||write.isPending} onClick={()=>write.mutate({route:'outreach',data:{event,confirmed,notes}})}>Record manual event</Button>
    </>}
    <ErrorNotice error={write.error}/>{message&&<p role="status">{message}</p>}<Link to={'/applications?job='+job+'&contact='+id}>Application Assistant</Link>
  </div></Panel>
}
