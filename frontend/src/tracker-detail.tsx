import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { api, ApiError, json, queryPath, type Assessment, type Page } from './api'
import { Badge, Button, Empty, ErrorNotice, ExternalLink, Loading, Modal, PageHeader, Pagination, Panel, SelectField, label } from './ui'
import { ApplicationForm, Choice, DeadlineField, Field, TransitionForm, dateDisplay, formValues, show, stageKinds, trackerRoot, trackerStats,
  type Child, type Event, type Item, type Statistics } from './tracker-shared'

type Editor={kind:string;record?:Child}
type DraftVersion={draft_id:number;version:number;settings:{material:string}}
const paths:Record<string,string>={stage:'stages',followup:'followups',contact:'contacts',note:'notes'}
const titles:Record<string,string>={stage:'Recruitment stages',followup:'Follow-ups',contact:'Contacts',material:'Linked drafts'}

export function TrackerDetail({id}:{id:number}){
  const client=useQueryClient()
  const path=trackerRoot+'/'+id
  const record=useQuery({queryKey:['tracker','detail',id],queryFn:()=>api<Item>(path)})
  const stat=useQuery({queryKey:trackerStats,queryFn:()=>api<Statistics>('/applications/stats')})
  const [offset,setOffset]=useState(0)
  const timeline=useQuery({queryKey:['tracker','timeline',id,offset],queryFn:()=>api<Page<Event>>(queryPath(path+'/timeline',{limit:20,offset}))})
  const item=record.data
  const [editor,setEditor]=useState<Editor|null>(null)
  const [edit,setEdit]=useState(false)
  const [transition,setTransition]=useState(false)
  const [archive,setArchive]=useState(false)
  const [materials,setMaterials]=useState(false)
  const match=useQuery({queryKey:['tracker','match',item?.job_id],enabled:!!item?.job_id,retry:false,queryFn:()=>api<Assessment>('/jobs/'+item?.job_id+'/match')})
  const zone=stat.data?.timezone||'Asia/Kolkata'
  function refresh(){void client.invalidateQueries({queryKey:['tracker']})}
  const archiveItem=useMutation({mutationFn:()=>api<Item>(path,json('PATCH',{revision:item?.revision,archived:!item?.archived})),onSuccess:()=>{setArchive(false);refresh()}})
  if(record.isPending)return <Loading/>
  if(!item)return <ErrorNotice error={record.error}/>
  const submitted=item.submission_snapshot
  const children=item.records||[]
  return <>
    <Link className="back" to="/tracker">Back to Applications</Link>
    <PageHeader title={item.title} description={item.company} actions={<>
      <Button kind="primary" onClick={()=>setTransition(true)}>Record status change</Button><Button onClick={()=>setEdit(true)}>Edit application</Button>
      <Button onClick={()=>setArchive(true)}>{item.archived?'Restore':'Archive'} application</Button></>}/>
    <div className="detail-meta"><Badge value={item.status}/>{item.archived&&<Badge value="Archived"/>}<span className="tag">{item.source}</span><span className="tag">{label(item.priority)} priority</span></div>
    <div className="detail-grid">
      <div className="stack">
        <Panel title="Recruitment timeline" aside={<Button onClick={()=>setEditor({kind:'note'})}>Add note</Button>}><div className="panel-body">
          {timeline.isPending?<Loading/>:timeline.data?.items.length?<><ol className="pipeline-timeline">{timeline.data.items.map(event=><li key={event.id}>
            <strong>{label(event.kind)}</strong><p className="muted">{event.occurred_on?'Occurred '+event.occurred_on+' · ':''}Recorded {dateDisplay(event.recorded_at,zone)}</p>
            {(event.previous_status||event.new_status)&&<p>{event.previous_status?label(event.previous_status)+' → ':''}{label(event.new_status)}</p>}
            {show(event.references.name)&&<p>{show(event.references.name)}</p>}
            {event.references.draft_id!=null&&<p>Draft #{show(event.references.draft_id)} · v{show(event.references.version)}</p>}
            {event.notes&&<p className="description">{event.notes}</p>}
          </li>)}</ol><Pagination total={timeline.data.total} limit={20} offset={offset} onChange={setOffset}/></>:<ErrorNotice error={timeline.error}/>}
        </div></Panel>
        {['stage','followup','contact','material'].map(kind=><Panel key={kind} title={titles[kind]} aside={
          kind==='material'?item.job_id&&<Button onClick={()=>setMaterials(true)}>Link saved draft</Button>:
          <Button onClick={()=>setEditor({kind})}>{kind==='stage'?'Add stage':kind==='contact'?'Add contact':'Add follow-up'}</Button>
        }><div className="panel-body stack">
          {!children.some(child=>child.kind===kind)?<Empty title={kind==='stage'?'No assessments or interviews':kind==='contact'?'No contacts':kind==='material'?'No linked drafts':'No follow-ups'}/>:
            children.filter(child=>child.kind===kind).map(child=><RecordCard key={child.id} child={child} zone={zone} edit={()=>setEditor({kind,record:child})}/>)}
        </div></Panel>)}
      </div>
      <div className="stack">
        <Panel title="Application record"><div className="panel-body">
          <div className="quick-facts">
            <div><span>Submitted on</span><strong>{item.application_date||'Submission unrecorded'}</strong></div>
            <div><span>Location</span><strong>{item.location||'—'}</strong></div>
            <div><span>Employment</span><strong>{label(show(item.employment_type))} · {label(show(item.work_mode))}</strong></div>
            <div><span>Compensation</span><strong>{show(item.compensation)||'—'}</strong></div>
            <div><span>Application deadline</span><strong>{dateDisplay(item.application_deadline,zone)||'—'}</strong></div>
            <div><span>Next action</span><strong>{show(item.next_action)||'—'} {dateDisplay(item.next_action_deadline,zone)}</strong></div>
            <div><span>Last follow-up</span><strong>{dateDisplay(item.last_follow_up_date,zone)||'—'}</strong></div>
            <div><span>Next follow-up</span><strong>{dateDisplay(item.next_follow_up_date,zone)||'—'}</strong></div>
            <div><span>Resume selected</span><strong>{item.resume_snapshot?item.resume_snapshot.name+' · v'+item.resume_snapshot.version:'None recorded'}</strong></div>
          </div>
          {submitted&&<div className="subcard"><strong>Submission snapshot</strong><p>{submitted.company} · {submitted.title} · {submitted.application_date}</p><p>Resume used: {submitted.resume_snapshot?submitted.resume_snapshot.name+' · v'+submitted.resume_snapshot.version:'Unrecorded'}</p>
            {!!submitted.draft_versions?.length&&<p>Linked at submission: {submitted.draft_versions.map(draft=>'#'+draft.draft_id+' v'+draft.version).join(', ')}</p>}
          </div>}
          {!!item.notes&&<><h3 className="section-title">Notes</h3><p className="description">{show(item.notes)}</p></>}
          {!!item.description&&<details className="subcard"><summary>Stored job description</summary><pre className="description">{show(item.description)}</pre></details>}
          <div className="actions mt-3"><ExternalLink url={item.application_url}>Open application site</ExternalLink>
            {item.job_id&&<><Link className="btn secondary" to={'/jobs/'+item.job_id}>Catalog job</Link><Link className="btn secondary" to={'/applications?job='+item.job_id}>Prepare application</Link><Link className="btn secondary" to={"/research?job="+item.job_id}>Recruiter discovery</Link></>}
          </div>
        </div></Panel>
        {item.job_id&&<Panel title="Catalog assessment"><div className="panel-body">
          {match.isPending?<Loading/>:match.data?<><Badge value={match.data.stale?'Stale':match.data.eligibility}/>
            <p>Match score: {match.data.overall_score??'Unavailable'}</p>
            <ul className="reason-list">{match.data.assessment.hard_failures.map(reason=><li key={reason}>{reason}</li>)}</ul></>:
            match.error instanceof ApiError&&match.error.status===404?<p>No assessment recorded.</p>:<ErrorNotice error={match.error}/>}
        </div></Panel>}
      </div>
    </div>
    {edit&&<ApplicationForm item={item} onClose={()=>setEdit(false)} onSaved={()=>{setEdit(false);refresh()}}/>}
    {transition&&<TransitionForm item={item} onClose={()=>setTransition(false)} onSaved={()=>{setTransition(false);refresh()}}/>}
    {editor&&<RelatedForm editor={editor} path={path} close={()=>setEditor(null)} saved={()=>{setEditor(null);setOffset(0);refresh()}}/>}
    {materials&&item.job_id&&<MaterialForm path={path} jobId={item.job_id} close={()=>setMaterials(false)} saved={()=>{setMaterials(false);refresh()}}/>}
    {archive&&<Modal title={item.archived?'Restore application?':'Archive application?'} onClose={()=>setArchive(false)}><div className="dialog-body">
      <p>Application history and submission counts are retained.</p><ErrorNotice error={archiveItem.error}/>
      <div className="form-actions"><Button onClick={()=>setArchive(false)}>Cancel</Button><Button kind={item.archived?'primary':'danger'} disabled={archiveItem.isPending} onClick={()=>archiveItem.mutate()}>{item.archived?'Restore':'Archive'}</Button></div>
    </div></Modal>}
  </>
}

function RecordCard({child,zone,edit}:{child:Child;zone:string;edit:()=>void}){
  const data=child.payload
  const stamp=(key:string)=>dateDisplay(data[key],show(data.timezone)||zone)
  const pairs=child.kind==='stage'?[['Starts',stamp('start')],['Deadline',stamp('deadline')],['Time zone',show(data.timezone)],
    ['Expected duration',data.duration_minutes?show(data.duration_minutes)+' minutes':''],['Location',show(data.location)],['Completed',stamp('completed_at')],['Outcome',show(data.outcome)]]:
    child.kind==='followup'?[['Due',stamp('due')],['Priority',label(show(data.priority))],['Completed',stamp('completed_on')]]:
      child.kind==='contact'?[['Role',show(data.role)],['Company',show(data.company)],['Email',show(data.email)],['Source',show(data.source)],['Last contact',stamp('last_contact')]]:[]
  return <article className="subcard">
    <div className="actions"><strong>{show(data.name||data.purpose)||(label(show(data.material))+' #'+show(data.draft_id)+' · v'+show(data.version))}</strong>
      {!!data.status&&<Badge value={show(data.status)}/>}
      {child.kind!=='material'&&<Button kind="ghost" onClick={edit}>Edit {child.kind==='followup'?'follow-up':child.kind}</Button>}</div>
    {child.kind==='stage'&&<p className="muted">{label(show(data.kind))}</p>}
    <dl className="pipeline-fields">{pairs.filter(([,value])=>value).map(([key,value])=><div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}</dl>
    {['instructions','preparation','follow_up','notes'].filter(key=>data[key]).map(key=><div key={key}><strong>{label(key)}</strong><p className="description">{show(data[key])}</p></div>)}
    <ExternalLink url={show(data.meeting_url||data.linkedin_url)}>{child.kind==='contact'?'Open LinkedIn profile':'Open meeting link'}</ExternalLink>
    {child.kind==='material'&&<details><summary>Saved version snapshot</summary><pre className="description">{show(data.text)}</pre></details>}
  </article>
}

function RelatedForm({editor,path,close,saved}:{editor:Editor;path:string;close:()=>void;saved:()=>void}){
  const data=editor.record?.payload||{}
  const id=editor.record?.id
  const title=(id?'Edit ':'Add ')+(editor.kind==='followup'?'follow-up':editor.kind)
  const request=useMutation({mutationFn:(values:Record<string,unknown>)=>api(path+'/'+paths[editor.kind]+(id?'/'+id:''),json(id?'PATCH':'POST',values)),onSuccess:saved})
  const [stageStatus,setStageStatus]=useState(show(data.status)||'pending')
  return <Modal title={title} onClose={close}><form className="dialog-body" onSubmit={event=>{
    event.preventDefault();const values=formValues(event.currentTarget)
    if(editor.kind==='stage')values.status=stageStatus
    request.mutate(values)
  }}><ErrorNotice error={request.error}/>
    <div className="form-grid">
      {editor.kind==='stage'&&<>
        <Choice name="kind" title="Stage type" options={stageKinds} value={data.kind||'online_assessment'}/>
        <Field name="name" title="Stage name" value={data.name} required/>
        <Field name="start" title="Scheduled start" value={data.start} placeholder="2026-12-03T10:00:00+05:30"/>
        <DeadlineField name="deadline" value={data.deadline}/>
        <Field name="timezone" title="Stage time zone" value={data.timezone} placeholder="Default tracker time zone"/>
        <Field name="duration_minutes" title="Expected minutes" type="number" value={data.duration_minutes}/>
        <Field name="location" value={data.location}/><Field name="meeting_url" title="Meeting URL" type="url" value={data.meeting_url}/>
        <SelectField name="Stage status" value={stageStatus} options={['pending','scheduled','completed','canceled']} empty="" onChange={setStageStatus}/>
        {stageStatus==='completed'&&<Field name="completed_at" title="Completed at" value={data.completed_at} placeholder="ISO timestamp with offset"/>}
        <Field name="outcome" value={data.outcome}/><Field name="instructions" type="textarea" value={data.instructions}/>
        <Field name="preparation" title="Preparation notes" type="textarea" value={data.preparation}/>
        <Field name="follow_up" title="Follow-up notes" type="textarea" value={data.follow_up}/>
      </>}
      {editor.kind==='followup'&&<>
        <Field name="purpose" required value={data.purpose}/><DeadlineField name="due" value={data.due}/>
        <Choice name="priority" title="Priority" value={data.priority||'normal'} options={['low','normal','high']}/>
        <Choice name="status" title="Follow-up status" value={data.status||'pending'} options={['pending','completed','canceled']}/>
        <Field name="completed_on" type="date" value={data.completed_on}/><Field name="notes" type="textarea" value={data.notes}/>
      </>}
      {editor.kind==='contact'&&<>
        <Field name="name" required value={data.name}/><Field name="company" value={data.company}/><Field name="role" value={data.role}/>
        <Field name="email" value={data.email} type="email"/><Field name="linkedin_url" title="LinkedIn URL" value={data.linkedin_url} type="url"/>
        <Field name="source" value={data.source}/><Field name="last_contact" type="date" value={data.last_contact}/><Field name="notes" type="textarea" value={data.notes}/>
      </>}
      {editor.kind==='note'&&<Field name="notes" type="textarea" required/>}
    </div>
    <div className="form-actions"><Button onClick={close}>Cancel</Button><Button type="submit" kind="primary" disabled={request.isPending}>Save {editor.kind==='followup'?'follow-up':editor.kind}</Button></div>
  </form></Modal>
}
function MaterialForm({path,jobId,close,saved}:{path:string;jobId:number;close:()=>void;saved:()=>void}){
  const [family,setFamily]=useState('')
  const [version,setVersion]=useState('')
  const [draftOffset,setDraftOffset]=useState(0)
  const [versionOffset,setVersionOffset]=useState(0)
  const drafts=useQuery({queryKey:['tracker','draft-choices',jobId,draftOffset],queryFn:()=>api<Page<DraftVersion>>(queryPath('/application-drafts',{job_id:jobId,limit:20,offset:draftOffset}))})
  const versions=useQuery({queryKey:['tracker','version-choices',family,versionOffset],enabled:!!family,
    queryFn:()=>api<Page<DraftVersion>>(queryPath('/application-drafts/'+family+'/versions',{limit:20,offset:versionOffset}))})
  const save=useMutation({mutationFn:()=>api(path+'/materials',json('POST',{draft_id:Number(family),version:Number(version)})),onSuccess:saved})
  return <Modal title="Link a saved draft version" onClose={close}><div className="dialog-body">
    <ErrorNotice error={drafts.error||versions.error||save.error}/>
    {drafts.isPending?<Loading/>:drafts.data?.items.length?<>
      <SelectField name="Saved draft" value={family} empty="Choose a draft" options={drafts.data.items.map(item=>[String(item.draft_id),label(item.settings.material)+' #'+item.draft_id])} onChange={value=>{setFamily(value);setVersion('');setVersionOffset(0)}}/>
      {drafts.data.total>20&&<Pagination total={drafts.data.total} limit={20} offset={draftOffset} onChange={value=>{setFamily('');setVersion('');setDraftOffset(value)}}/>}
      {family&&<SelectField name="Saved version" value={version} empty="Choose an exact version" options={(versions.data?.items||[]).map(item=>[String(item.version),'v'+item.version])} onChange={setVersion}/>}
      {family&&versions.data&&versions.data.total>20&&<Pagination total={versions.data.total} limit={20} offset={versionOffset} onChange={value=>{setVersion('');setVersionOffset(value)}}/>}
    </>:drafts.data&&<Empty title="No saved drafts"><Link to={'/applications?job='+jobId}>Prepare application</Link></Empty>}
    <div className="form-actions"><Button onClick={close}>Cancel</Button><Button kind="primary" disabled={!family||!version||save.isPending} onClick={()=>save.mutate()}>Link version</Button></div>
  </div></Modal>
}
