import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { Clipboard, Download, FilePenLine } from 'lucide-react'
import { api, json, queryPath, type Job, type Page, type Resume } from './api'
import { Badge, Button, Empty, ErrorNotice, ExternalLink, Loading, Modal, PageHeader, Panel, SelectField } from './ui'

import { ContactCard } from './research'

const materials: [string,string][] = [
  ['email','Hiring-team application email'],['cover_letter','Cover letter'],['linkedin_message','LinkedIn recruiter message'],
  ['referral','LinkedIn referral request'],['introduction','Short hiring-team introduction'],['interest','Why are you interested in this role?'],
  ['fit','Why are you a good fit?'],['technical','Brief technical experience'],['project','Relevant project description'],
  ['skills','Skills and technology stack summary'],['additional','Additional information'],['custom','Custom application question'],
]
const tones: [string,string][] = [['natural','Natural fresher'],['concise','Concise professional'],['formal','Formal'],['technical','Technical'],['linkedin','Short LinkedIn message']]
type Readiness = {title:string;company:string|null;vacancy:{status:string;warnings:string[]};eligibility:string|null;assessment_stale:boolean;
  preference_suitability:string|null;score:number|null;hard_failures:string[];recommended_resume_id:number|null;application_url:string|null;
  application_requirements:string[];known_questions:string[];missing_profile:string[];draft_count:number;ready_count:number}
type Draft = {draft_id:number;version:number;text:string;generated_text:string;provider:string;status:string;stale:boolean;warnings:string[];
  settings:{material:string;resume_id:number;question:string|null;character_limit:number|null;word_limit:number|null;tone:string};
  evidence:{claim:string;field:string;source:string;resume_evidence_ids:number[]}[]}
type Suggestions = {documented_skills:string[];missing_evidence:string[];supported_keywords:string[];
  projects:{name:string|null;skills:string[]}[];suggestions:string[];requirements:{snippet:string;priority:string}[]}
const listTitle = (draft:Draft) => draft.settings.question || materials.find(([key])=>key===draft.settings.material)?.[1] || draft.settings.material
const list = (values:string[], fallback:string) => values.length ? <ul className="reason-list">{values.map((value,index)=><li key={index}>{value}</li>)}</ul> : <p className="muted">{fallback}</p>

export function ApplicationPage() {
  const [params,setParams]=useSearchParams()
  const [title,setTitle]=useState('')
  const [search,setSearch]=useState('')
  const [offset,setOffset]=useState(0)
  const jobId=Number(params.get('job'))
  const jobs=useQuery({queryKey:['application-jobs',search,offset],queryFn:()=>api<Page<Job>>(queryPath('/jobs',{title:search,limit:30,offset}))})
  return <>
    <PageHeader title="Application Assistant" description="Prepare and review application materials using your local evidence."/>
    <Panel title="Stored job"><div className="panel-body">
      <form className="actions" onSubmit={event=>{event.preventDefault();setOffset(0);setSearch(title.trim())}}><label className="field"><span>Find job by title</span><input value={title} onChange={event=>setTitle(event.target.value)}/></label><Button type="submit">Search jobs</Button></form>
      <ErrorNotice error={jobs.error}/><SelectField name="Select job" value={jobId?String(jobId):''} empty="Choose a stored job" onChange={value=>setParams(value?{job:value}:{})}
        options={[...(jobId&&!jobs.data?.items.some(item=>item.id===jobId)?[[String(jobId),'Selected job #'+jobId] as [string,string]]:[]),
          ...(jobs.data?.items||[]).map((item):[string,string]=>[String(item.id),item.title+' · '+(item.company||'Unknown company')])]}/>
      {jobs.isPending&&<Loading text="Loading stored jobs…"/>}
      {jobs.data&&jobs.data.total>30&&<div className="actions mt-2"><Button disabled={!offset} onClick={()=>setOffset(offset-30)}>Previous jobs</Button><Button disabled={offset+30>=jobs.data.total} onClick={()=>setOffset(offset+30)}>More jobs</Button></div>}
    </div></Panel>
    {jobId>0&&Number(params.get("contact"))>0&&<ContactCard key={params.get("contact")} id={Number(params.get("contact"))} job={jobId}/>}
    {jobId>0?<DraftWorkspace key={jobId} jobId={jobId}/>:<Empty title="Select a job to prepare application materials"><Link to="/jobs">Open Job Explorer</Link></Empty>}
  </>
}

function DraftWorkspace({jobId}:{jobId:number}) {
  const client=useQueryClient()
  const [pickedResume,setPickedResume]=useState('')
  const [material,setMaterial]=useState('email')
  const [tone,setTone]=useState('natural')
  const [question,setQuestion]=useState('')
  const [chars,setChars]=useState('')
  const [words,setWords]=useState('')
  const [active,setActive]=useState<Draft|null>(null)
  const [text,setText]=useState('')
  const [format,setFormat]=useState('txt')
  const [message,setMessage]=useState('')
  const [localError,setLocalError]=useState<unknown>(null)
  const [confirm,setConfirm]=useState<'remove'|'regenerate'|'leave'|null>(null)
  const [pendingSelection,setPendingSelection]=useState<Draft|null>(null)
  const [draftOffset,setDraftOffset]=useState(0)
  const [historyOffset,setHistoryOffset]=useState(0)
  const ready=useQuery({queryKey:['application-readiness',jobId],queryFn:()=>api<Readiness>('/jobs/'+jobId+'/application-readiness')})
  const resumes=useQuery({queryKey:['resumes'],queryFn:()=>api<Page<Resume>>('/resumes')})
  const drafts=useQuery({queryKey:['application-drafts',jobId,draftOffset],queryFn:()=>api<Page<Draft>>(queryPath('/application-drafts',{job_id:jobId,limit:10,offset:draftOffset}))})
  const listResumes=resumes.data?.items.filter(item=>item.active)||[]
  const recommendation=listResumes.find(item=>item.id===ready.data?.recommended_resume_id)
  const resumeId=pickedResume||String(recommendation?.id||listResumes[0]?.id||'')
  const suggestion=useQuery({queryKey:['resume-suggestions',jobId,resumeId],enabled:!!resumeId,
    queryFn:()=>api<Suggestions>('/jobs/'+jobId+'/resume-suggestions?resume_id='+resumeId)})
  const history=useQuery({queryKey:['draft-versions',active?.draft_id,historyOffset],enabled:!!active,
    queryFn:()=>api<Page<Draft>>(queryPath('/application-drafts/'+active?.draft_id+'/versions',{limit:10,offset:historyOffset}))})
  const dirty=!!active&&text!==active.text
  const latest=drafts.data?.items.find(item=>item.draft_id===active?.draft_id)|| (historyOffset===0?history.data?.items[0]:undefined)
  const current=!!latest&&active?.version===latest.version
  function select(draft:Draft) {setActive(draft);setText(draft.text);setMessage('');setLocalError(null)}
  function changeDraft(draft:Draft) {
    if(dirty){setPendingSelection(draft);setConfirm('leave');return}
    if(active?.draft_id!==draft.draft_id)setHistoryOffset(0)
    select(draft)
  }
  function refresh(draft:Draft) {
    setHistoryOffset(0);setDraftOffset(0);select(draft)
    void client.invalidateQueries({queryKey:['application-drafts',jobId]})
    void client.invalidateQueries({queryKey:['draft-versions',draft.draft_id]})
    void client.invalidateQueries({queryKey:['application-readiness',jobId]})
  }
  const generate=useMutation({mutationFn:()=>api<Draft>('/application-drafts/generate',json('POST',{job_id:jobId,resume_id:Number(resumeId),material,tone,question:material==='custom'?question:null,character_limit:chars?Number(chars):null,word_limit:words?Number(words):null})),onSuccess:refresh})
  const save=useMutation({mutationFn:(status:string)=>api<Draft>('/application-drafts/'+active?.draft_id,json('PATCH',{version:active?.version,text,status})),onSuccess:draft=>{refresh(draft);setMessage('Draft version saved locally.')}})
  const regenerate=useMutation({mutationFn:()=>api<Draft>('/application-drafts/'+active?.draft_id+'/regenerate',json('POST',{version:active?.version})),onSuccess:draft=>{refresh(draft);setMessage('New generated version saved. Earlier versions are available in history.')}})
  const exportDraft=useMutation({mutationFn:()=>api<{filename:string}>('/application-drafts/'+active?.draft_id+'/export',json('POST',{version:active?.version,format})),onSuccess:data=>setMessage('Saved to data/applications/exports/'+data.filename)})
  const remove=useMutation({mutationFn:()=>api<unknown>('/application-drafts/'+active?.draft_id,json('DELETE')),onSuccess:()=>{setActive(null);setText('');setMessage('Draft and its versions deleted.');void client.invalidateQueries({queryKey:['application-drafts',jobId]});void client.invalidateQueries({queryKey:['application-readiness',jobId]})}})
  const charCount=Array.from(text).length
  const wordCount=text.trim()?text.trim().split(/\s+/u).length:0
  const exceeds=!!active&&((active.settings.character_limit!=null&&charCount>active.settings.character_limit)||(active.settings.word_limit!=null&&wordCount>active.settings.word_limit))
  const busy=generate.isPending||save.isPending||regenerate.isPending||exportDraft.isPending||remove.isPending
  async function copy() {
    setLocalError(null)
    try {await navigator.clipboard.writeText(text);setMessage('Copied to clipboard.')}
    catch {setLocalError(new Error('Clipboard access failed. Select and copy the text from the editor.'))}
  }
  return <div className="detail-grid mt-3">
    <div className="stack">
      <Panel title="New material" aside={<FilePenLine size={18}/>}><form className="panel-body" onSubmit={event=>{event.preventDefault();generate.mutate()}}>
        <div className="form-grid">
          <SelectField name="Active resume" value={resumeId} options={listResumes.map(item=>[String(item.id),item.name])} empty={listResumes.length?'':'No active resume'} onChange={setPickedResume}/>
          <SelectField name="Material type" value={material} options={materials} empty="" onChange={setMaterial}/>
          <SelectField name="Writing style" value={tone} options={tones} empty="" onChange={setTone}/>
          <label className="field"><span>Character limit</span><input type="number" min="1" max="20000" value={chars} onChange={event=>setChars(event.target.value)}/></label>
          <label className="field"><span>Word limit</span><input type="number" min="1" max="4000" value={words} onChange={event=>setWords(event.target.value)}/></label>
          {material==='custom'&&<label className="field wide"><span>Application question</span><textarea required maxLength={2000} rows={3} value={question} onChange={event=>setQuestion(event.target.value)}/></label>}
        </div>
        {dirty&&<p className="muted mt-2">Save the current edits before generating another draft.</p>}
        <ErrorNotice error={resumes.error||generate.error}/>
        <div className="form-actions"><Button type="submit" kind="primary" disabled={!resumeId||busy||dirty}>{generate.isPending?'Generating…':'Generate draft'}</Button></div>
      </form></Panel>
      <Panel title="Draft editor" aside={active&&<Badge value={active.stale?'Stale':active.status}/>}><div className="panel-body">
        <ErrorNotice error={save.error||regenerate.error||exportDraft.error||remove.error||localError}/>
        {message&&<p role="status" className="notice good">{message}</p>}
        {active?<div className="stack">
          <p><strong>{listTitle(active)}</strong> · version {active.version} · {active.provider}</p>
          {active.generated_text!==active.text&&<details className="subcard"><summary>Original generated text</summary><pre className="description">{active.generated_text}</pre></details>}
          {active.stale&&<div className="notice warn">Source evidence changed. Review this text or regenerate from current evidence.</div>}
          {!current&&<div className="notice warn">Historical version. Open the latest version to edit or regenerate.</div>}
          <label className="field"><span>Draft text</span><textarea rows={13} maxLength={20000} value={text} readOnly={!current} onChange={event=>setText(event.target.value)}/></label>
          <p className={exceeds?'notice warn':'muted'} aria-live="polite">{charCount}{active.settings.character_limit!=null?' / '+active.settings.character_limit:''} characters · {wordCount}{active.settings.word_limit!=null?' / '+active.settings.word_limit:''} words</p>
          <div className="actions"><Button onClick={()=>void copy()} disabled={!text}><Clipboard size={15}/> Copy</Button>
            <Button kind="primary" disabled={busy||!current||exceeds} onClick={()=>save.mutate('draft')}>Save draft</Button>
            <Button disabled={busy||!current||exceeds||!text.trim()||active.stale} onClick={()=>save.mutate('ready')}>Save as ready</Button>
            <Button disabled={busy||!current||dirty} onClick={()=>setConfirm('regenerate')}>Regenerate</Button></div>
          <div className="actions"><SelectField name="Export format" value={format} options={['txt','md','json']} empty="" onChange={setFormat}/>
            <Button disabled={busy||dirty} onClick={()=>exportDraft.mutate()}><Download size={15}/> Export saved version</Button>
            <Button kind="danger" disabled={busy||dirty} onClick={()=>setConfirm('remove')}>Delete draft</Button></div>
          <p className="muted">JSON exports all saved custom questions and answers for this job. Review edits before sharing.</p>
        </div>:<Empty title="No draft selected">Generate a draft or open a saved version.</Empty>}
      </div></Panel>
      {active&&<Panel title="Draft evidence and warnings"><div className="panel-body">
        {list(active.warnings,'No generation warnings.')}
        {active.evidence.map(item=><div className="subcard" key={item.field}><strong>{item.claim}</strong><p className="muted">Confirmed profile · {item.field}{item.resume_evidence_ids.length?' · Resume evidence #'+item.resume_evidence_ids.join(', #'):''}</p></div>)}
        {active.generated_text!==text&&<p className="muted">These references describe the generated text. Review any claims you added.</p>}
      </div></Panel>}
    </div>
    <div className="stack">
      <Panel title="Application readiness"><div className="panel-body">
        {ready.isPending?<Loading/>:ready.isError?<ErrorNotice error={ready.error}/>:ready.data&&<>
          <Link className="row-link" to={'/jobs/'+jobId}>{ready.data.title}</Link><p className="muted">{ready.data.company}</p>
          <div className="detail-meta"><Badge value={ready.data.vacancy.status}/><Badge value={ready.data.assessment_stale?'Stale':ready.data.eligibility||'Not evaluated'}/><Badge value={ready.data.preference_suitability||'Unknown preferences'}/></div>
          <p>Match score: {ready.data.score==null?'Unavailable':ready.data.score+' / 100'}</p>
          <p>Recommended resume: {recommendation?.name||'None currently recommended'}</p>
          <p>Current drafts marked ready: {ready.data.ready_count} of {ready.data.draft_count}</p>
          {ready.data.hard_failures.length>0&&<div className="notice warn"><div><strong>Confirmed eligibility failures</strong>{list(ready.data.hard_failures,'')}</div></div>}
          {ready.data.vacancy.warnings.length>0&&list(ready.data.vacancy.warnings,'')}
          <h3 className="section-title">Listed application requirements</h3>{list(ready.data.application_requirements,'The listing does not specify required materials.')}
          <h3 className="section-title">Known application questions</h3>{list(ready.data.known_questions,'Enter any questions shown on the application form.')}
          <h3 className="section-title">Missing profile information</h3>{list(ready.data.missing_profile,'The readiness fields checked are present.')}
          <div className="actions mt-3"><Link className="text-link" to="/profile">Review profile</Link><Link className="btn secondary" to={"/tracker?job="+jobId}>Track application</Link><Link className="btn secondary" to={"/research?job="+ jobId}>Recruiter discovery</Link><ExternalLink url={ready.data.application_url}>Open official application</ExternalLink></div>
        </>}
      </div></Panel>
      <Panel title="Saved drafts"><div className="panel-body">
        {drafts.isPending?<Loading/>:drafts.isError?<ErrorNotice error={drafts.error}/>:drafts.data?.items.length?
          <ul className="reason-list">{drafts.data.items.map(item=><li key={item.draft_id}><Button kind="ghost" onClick={()=>changeDraft(item)}>{listTitle(item)} · v{item.version}</Button></li>)}</ul>:<Empty title="No saved drafts for this job"/>}
        {(drafts.data?.total||0)>10&&<div className="actions"><Button disabled={!draftOffset} onClick={()=>setDraftOffset(draftOffset-10)}>Previous drafts</Button><Button disabled={draftOffset+10>=(drafts.data?.total||0)} onClick={()=>setDraftOffset(draftOffset+10)}>More drafts</Button></div>}
        {active&&<><h3 className="section-title">Version history</h3><ErrorNotice error={history.error}/><div className="actions">{history.data?.items.map(item=><Button key={item.version} aria-pressed={item.version===active.version} onClick={()=>changeDraft(item)}>v{item.version}</Button>)}</div>
          {(history.data?.total||0)>10&&<div className="actions mt-2"><Button disabled={!historyOffset} onClick={()=>setHistoryOffset(historyOffset-10)}>Newer versions</Button><Button disabled={historyOffset+10>=(history.data?.total||0)} onClick={()=>setHistoryOffset(historyOffset+10)}>Older versions</Button></div>}</>}
      </div></Panel>
      <Panel title="Resume improvement suggestions"><div className="panel-body">
        {suggestion.isFetching&&<Loading/>}<ErrorNotice error={suggestion.error}/>{suggestion.data&&<>
          <h3 className="section-title">Already documented</h3>{list(suggestion.data.documented_skills,'No direct skill coverage found.')}
          <h3 className="section-title">Relevant projects</h3>{list(suggestion.data.projects.map(project=>(project.name||'Resume project evidence')+' · '+project.skills.join(', ')),'No aligned projects detected.')}
          <h3 className="section-title">Missing evidence</h3>{list(suggestion.data.missing_evidence,'No missing keywords detected among extracted skill requirements.')}
          <h3 className="section-title">Confirmed keywords to consider</h3>{list(suggestion.data.supported_keywords,'No additional confirmed keywords found.')}
          {list(suggestion.data.suggestions,'Review the selected PDF before making changes.')}
          <details className="subcard"><summary>Extracted job evidence</summary>{list(suggestion.data.requirements.filter(item=>item.priority!=='informational').map(item=>item.snippet),'No explicit requirements extracted.')}</details>
        </>}
      </div></Panel>
    </div>
    {confirm&&<Modal title={confirm==='remove'?'Delete draft and all versions?':confirm==='leave'?'Discard unsaved edits?':'Generate a new version?'} onClose={()=>setConfirm(null)}><div className="dialog-body">
      <p>{confirm==='remove'?'Files already exported stay in the export directory.':confirm==='leave'?'Saved versions remain available.':'Earlier versions and saved edits remain in history.'}</p>
      <div className="form-actions"><Button onClick={()=>setConfirm(null)}>Cancel</Button><Button kind={confirm==='remove'?'danger':'primary'} onClick={()=>{setConfirm(null);if(confirm==='remove')remove.mutate();else if(confirm==='regenerate')regenerate.mutate();else if(pendingSelection){if(active?.draft_id!==pendingSelection.draft_id)setHistoryOffset(0);select(pendingSelection)}}}>Confirm</Button></div>
    </div></Modal>}
  </div>
}
