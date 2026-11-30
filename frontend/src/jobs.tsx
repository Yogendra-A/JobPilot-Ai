import { useEffect, useState } from 'react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom'
import { ArrowLeft, ArrowRight, ArrowUpRight, BriefcaseBusiness, MapPin, Plus, SlidersHorizontal } from 'lucide-react'
import { ApiError, api, isRunning, queryPath, type Assessment, type Job, type Page, type Requirement, type Resume, type SearchRun } from './api'
import { ActiveRun, employment, JobActions, SearchDialog, workModes } from './search'
import { Badge, Button, dateText, Empty, ErrorNotice, ExternalLink, label, Loading, PageHeader, Pagination, Panel, SelectField } from './ui'

const PAGE_SIZE=12
const enumFilters: {key:string; label:string; options:(string|[string,string])[]}[]=[
  {key:'work_mode',label:'Work mode',options:workModes}, {key:'employment_type',label:'Employment type',options:employment},
  {key:'eligibility',label:'Eligibility',options:['ELIGIBLE','NEEDS_REVIEW','INELIGIBLE']},
  {key:'seniority',label:'Seniority',options:['intern','junior','mid','senior']}, {key:'vacancy_status',label:'Vacancy',options:['open','closed','not_found']},
  {key:'reality',label:'Freshness',options:['fresh','stale','likely-evergreen']},
]
const sorts:[string,string][]=[['discovered','Recently discovered'],['posted','Recently posted'],['score','Match score'],['company','Company'],['title','Job title']]
const filterKeys=['title','company','location','posted_since','posted_before','work_mode','employment_type','seniority','vacancy_status','eligibility','score_min','score_max','recommended_resume_id','catalog_source','reality','fake_freshness','sort','run_id']
const searchFields=['title','company','location','catalog_source']
const filterNames:Record<string,string>={title:'Role / job title',company:'Company',location:'Location',catalog_source:'Catalog source',score_min:'Minimum score',score_max:'Maximum score'}

export function Explorer() {
  const [params,setParams]=useSearchParams()
  const [draft,setDraft]=useState<Record<string,string>>(()=>Object.fromEntries(searchFields.map(key=>[key,params.get(key)||''])))
  const [combine,setCombine]=useState(false)
  const [runStatus,setRunStatus]=useState('')
  const location=useLocation()
  const open=params.get('find')==='1'
  const requestedRun=Number(params.get('run'))
  const offset=Math.max(0,Number(params.get('offset'))||0)
  const activeQuery=useQuery({queryKey:['runs','active'],queryFn:()=>api<Page<SearchRun>>('/search-runs?limit=1'),staleTime:0})
  const serverRun=activeQuery.data?.items[0]
  const activeRun=requestedRun||(isRunning(serverRun?.status)?serverRun?.id:0)
  const running=!!activeRun&&(isRunning(runStatus)||!runStatus)
  const resumes=useQuery({queryKey:['resumes'],queryFn:()=>api<Page<Resume>>('/resumes')})
  const filters:Record<string,string>=Object.fromEntries(filterKeys.flatMap(key=>{const value=params.get(key);return value?[[key,(key==='posted_since'||key==='posted_before')&&value.length===10?value+'T00:00:00Z':value]]:[]}))
  const path=queryPath('/dashboard/jobs',{...filters,limit:PAGE_SIZE,offset})
  const jobs=useQuery({queryKey:['jobs',path],queryFn:({signal})=>api<Page<Job>>(path,{signal}),placeholderData:keepPreviousData})
  useEffect(()=>{
    const timer=window.setTimeout(()=>setParams(previous=>{
      if(searchFields.every(key=>(previous.get(key)||'')===draft[key])) return previous
      const next=new URLSearchParams(previous)
      for(const key of searchFields) if(draft[key]) next.set(key,draft[key]);else next.delete(key)
      next.delete('offset')
      return next
    },{replace:true}),300)
    return ()=>window.clearTimeout(timer)
  },[draft,setParams])
  const set=(key:string,value:string,reset=true)=>setParams(previous=>{
    const next=new URLSearchParams(previous)
    if(value)next.set(key,value);else next.delete(key)
    if(reset&&key!=='offset')next.delete('offset')
    return next
  })
  const clear=()=>{
    setDraft(Object.fromEntries(searchFields.map(key=>[key,''])))
    const keep=new URLSearchParams()
    if(requestedRun)keep.set('run',String(requestedRun))
    setParams(keep)
  }
  const textField=(key:string,placeholder?:string)=><label key={key} className={'field '+(key==='title'?'searchbox':'')}><span>{filterNames[key]}</span><input placeholder={placeholder} value={draft[key]||''} onChange={e=>setDraft({...draft,[key]:e.target.value})}/></label>
  const fields=(keys:string[])=>enumFilters.filter(item=>keys.includes(item.key)).map(item=><SelectField key={item.key} name={item.label} value={params.get(item.key)||''} options={item.options} onChange={value=>set(item.key,value)}/>)
  return <>
    <PageHeader title="Job Explorer" description="Search and filter the local catalog. Open a listing to inspect the evidence behind its assessment." actions={<Button kind="primary" disabled={running} onClick={()=>set('find','1',false)}><Plus size={17}/> Find Jobs</Button>}/>
    <div className="stack">
      <JobActions running={running}/>
      {activeRun>0&&<ActiveRun key={activeRun} id={activeRun} combine={combine} onStatus={setRunStatus}/>}
      {params.get('run_id')&&<div className="notice">Showing jobs discovered by <Link className="text-link" to={'/history/'+params.get('run_id')}>Search #{params.get('run_id')}</Link></div>}
      <Panel title="Job catalog" aside={<span className="tiny">{jobs.data?.total??'—'} matching jobs</span>}>
        <div className="filters">{textField('title','Search roles…')}{textField('company','Any company')}{textField('location','Any location')}{fields(['work_mode','employment_type','eligibility'])}
          <SelectField name="Sort by" value={params.get('sort')||'discovered'} options={sorts} empty="" onChange={value=>set('sort',value)}/>
        </div>
        <details className="filter-more"><summary><SlidersHorizontal size={13} className="inline mr-1"/> More filters</summary><div className="filters">
          {fields(['seniority','vacancy_status','reality'])}{textField('catalog_source','Any source')}
          {['posted_since','posted_before'].map(key=><label className="field" key={key}><span>{key==='posted_since'?'Posted on or after':'Posted before'}</span><input type="date" value={(params.get(key)||'').slice(0,10)} onChange={e=>set(key,e.target.value)}/></label>)}
          {['score_min','score_max'].map(key=><label key={key} className="field"><span>{filterNames[key]}</span><input type="number" min="0" max="100" value={params.get(key)||''} onChange={e=>set(key,e.target.value)}/></label>)}
          <SelectField name="Recommended resume" value={params.get('recommended_resume_id')||''} options={(resumes.data?.items||[]).map(item=>[String(item.id),item.name])} onChange={value=>set('recommended_resume_id',value)}/>
          <SelectField name="Refreshed posting date" value={params.get('fake_freshness')||''} options={ [['true','Yes'],['false','No']] } onChange={value=>set('fake_freshness',value)}/>
          <Button onClick={clear}>Reset filters</Button>
        </div></details>
        {jobs.isPending?<Loading/>:jobs.isError?<ErrorNotice error={jobs.error} retry={()=>void jobs.refetch()}/>:jobs.data&&<>
          {jobs.data.items.length?<div className="table-wrap" aria-busy={jobs.isFetching}><table className="table explorer-table"><thead><tr><th>Job title</th><th>Company</th><th>Location</th><th>Work mode</th><th>Type</th><th>Posted</th><th>Vacancy</th><th>Eligibility</th><th>Score</th><th>Resume</th><th>Freshness</th><th aria-label="Actions"/></tr></thead><tbody>
            {jobs.data.items.map(job=><tr key={job.id}><td><Link className="row-link" to={'/jobs/'+job.id} state={{back:location.pathname+location.search}}>{job.title}</Link><small>{label(job.catalog_source)}</small></td><td>{job.company}</td><td>{job.original_location||'—'}</td><td>{label(job.work_mode)}</td><td>{label(job.employment_type)}</td><td>{dateText(job.posted_at)}</td><td><Badge value={job.vacancy_status||'Unknown'}/></td><td><Badge value={job.match?.stale?'Stale':job.match?.eligibility||'Not evaluated'}/></td><td className="score">{job.match?.stale?'—':job.match?.overall_score??'—'}</td><td>{!job.match?.stale&&job.match?.recommended_resume_id?(resumes.data?.items.find(item=>item.id===job.match?.recommended_resume_id)?.name||'#'+job.match.recommended_resume_id):'—'}</td><td>{job.fake_freshness?<Badge value="Refreshed date"/>:<Badge value={job.reality||'Unknown'}/>} {job.ghost_level&&<small>Ghost signal</small>}</td><td><Link className="btn ghost" aria-label={'Open '+job.title} to={'/jobs/'+job.id} state={{back:location.pathname+location.search}}><ArrowUpRight size={16}/></Link><Link className="btn ghost" to={"/tracker?job="+job.id}>Track application</Link><Link className="btn secondary" to={"/research?job="+ job.id}>Recruiter discovery</Link></td></tr>)}
          </tbody></table></div>:<Empty title="No jobs match these filters"><Button onClick={clear}>Reset filters</Button></Empty>}
          <Pagination total={jobs.data.total} offset={offset} limit={PAGE_SIZE} onChange={next=>set('offset',String(next),false)}/>
        </>}
      </Panel>
    </div>
    {open&&<SearchDialog blocked={running} onClose={()=>set('find','',false)} onStart={(id,auto)=>{
      setCombine(auto);setRunStatus('queued');setParams(previous=>{const next=new URLSearchParams(previous);next.delete('find');next.set('run',String(id));return next})
    }}/>}
  </>
}

export function RequirementRows({items}:{items:Requirement[]}) {
  return items.length?<div>{items.map((item,index)=><div key={index} className={'requirement '+(item.outcome==='FAIL'?'bad':item.outcome==='UNKNOWN'?'warn':'')}>
    <div className="detail-meta" style={{marginBottom:0}}><Badge value={item.outcome||item.priority}/><strong>{label(item.kind)}</strong><small>{label(item.source)} · {label(item.confidence)} confidence</small></div>
    <p>{item.snippet}</p>{item.explanation&&<p><strong>{item.explanation}</strong></p>}{item.ambiguity&&item.ambiguity!==item.explanation&&<small>{item.ambiguity}</small>}
    {Object.keys(item.details||{}).length>0&&<details><summary>Evidence values</summary><pre className="code-block">{JSON.stringify(item.details,null,2)}</pre></details>}
  </div>)}</div>:<p className="muted">No entries reported.</p>
}
function Money({job}:{job:Job}) {
  const amount=[job.salary_min,job.salary_max].filter((value,index,array)=>value!=null&&array.indexOf(value)===index).map(value=>value?.toLocaleString('en-IN'))
  return <>{amount.length?[job.salary_currency,amount.join('–'),job.salary_period?'/ '+job.salary_period:''].filter(Boolean).join(' '):'Undisclosed'}</>
}
export function JobDetail() {
  const {id}=useParams()
  const jobId=Number(id)
  const local=useLocation()
  const back=typeof local.state?.back==='string'&&local.state.back.startsWith('/jobs')?local.state.back:'/jobs'
  const jobQuery=useQuery({queryKey:['job',jobId],queryFn:({signal})=>api<Job>('/jobs/'+jobId,{signal})})
  const match=useQuery({queryKey:['matches','detail',jobId],queryFn:({signal})=>api<Assessment>('/jobs/'+jobId+'/match',{signal}),retry:false})
  const unassessed=match.error instanceof ApiError&&match.error.status===404
  const extracted=useQuery({queryKey:['job','requirements',jobId],queryFn:({signal})=>api<{requirements:Requirement[]}>('/jobs/'+jobId+'/requirements',{signal}),enabled:unassessed||!!match.data?.stale})
  const job=jobQuery.data
  const assessment=match.data?.assessment
  if(jobQuery.isPending) return <Loading/>
  if(!job) return <><Link className="back" to={back}><ArrowLeft size={16}/> Job Explorer</Link><ErrorNotice error={jobQuery.error}/></>
  return <>
    <Link className="back" to={back}><ArrowLeft size={16}/> Back to Job Explorer</Link>
    <PageHeader title={job.title} description={[job.company,job.original_location].filter(Boolean).join(' · ')} actions={<><Link className="btn primary" to={"/applications?job="+jobId}>Prepare application</Link><Link className="btn secondary" to={"/tracker?job="+jobId}>Track application</Link><Link className="btn secondary" to={"/research?job="+ jobId}>Recruiter discovery</Link><ExternalLink url={job.application_url||job.freehire_url}>Open application <ArrowUpRight size={16}/></ExternalLink></>}/>
    <div className="detail-meta"><Badge value={job.vacancy_status||'Unknown'}/><Badge value={match.data?.stale?'Stale':match.data?.eligibility||'Not evaluated'}/><span className="tag"><MapPin size={12} className="inline"/> {label(job.work_mode)}</span><span className="tag">{label(job.employment_type)}</span></div>
    <div className="stack"><JobActions jobId={jobId}/><div className="detail-grid">
      <div className="stack">
        <Panel title="Job description" aside={<BriefcaseBusiness size={18} className="muted"/>}><div className="panel-body">{job.description?<pre className="description">{job.description}</pre>:<Empty title="Full description unavailable">{job.summary}</Empty>}</div></Panel>
        <Panel title="Qualifications and evidence"><div className="panel-body">
          <h3 className="section-title">Required qualifications</h3><ul className="reason-list">{(job.mandatory_requirements||[]).map((text,i)=><li key={i}>{text}</li>)}</ul>
          <h3 className="section-title">Preferred qualifications</h3><ul className="reason-list">{(job.preferred_requirements||[]).map((text,i)=><li key={i}>{text}</li>)}</ul>
          <h3 className="section-title">Requirement-level evidence</h3>
          {extracted.isFetching&&!extracted.data?<Loading/>:<RequirementRows items={(extracted.data?.requirements||assessment?.requirements||[]).filter(item=>item.priority!=='informational')}/>}
          <ErrorNotice error={extracted.error}/>
        </div></Panel>
      </div>
      <div className="stack">
        <Panel title="Listing details"><div className="quick-facts"><div><span>Pay</span><strong><Money job={job}/></strong></div><div><span>Posted</span><strong>{dateText(job.posted_at)}</strong></div><div><span>Catalog source</span><strong>{label(job.catalog_source)}</strong></div><div><span>Last verification</span><strong>{dateText(job.vacancy_verified_at,true)}</strong></div><div><span>Freshness</span><strong>{label(job.reality)}{job.fake_freshness?' · Refreshed date':''}</strong></div>{job.ghost_level&&<div><span>Ghost indicator</span><strong>{label(job.ghost_level)}</strong></div>}</div>
          {assessment?.vacancy.warnings.length? <ul className="reason-list panel-body">{assessment.vacancy.warnings.map(reason=><li key={reason}>{reason}</li>)}</ul>:null}
        </Panel>
        <Panel title="Eligibility and match"><div className="panel-body">
          {match.isPending?<Loading/>:unassessed?<Empty title="This job has not been evaluated">Use Evaluate job to compare it with your profile.</Empty>:match.isError?<ErrorNotice error={match.error}/>:assessment&&<>
            {match.data?.stale&&<div className="notice warn">This assessment is stale. Evaluate again for a current decision.</div>}
            <div className="detail-meta"><Badge value={match.data?.eligibility}/><Badge value={match.data?.disposition}/><Badge value={assessment.preference_suitability.status}/></div>
            <p className="score">{assessment.score.score==null?'Incomplete assessment':assessment.score.score+' / 100 · '+(assessment.score.band||'Evidence alignment')}</p>
            {assessment.hard_failures.length>0&&<><h3 className="section-title">Confirmed mandatory failures</h3><ul className="reason-list">{assessment.hard_failures.map(reason=><li key={reason}>{reason}</li>)}</ul></>}
            {assessment.uncertain_requirements.length>0&&<><h3 className="section-title">Uncertain requirements</h3><ul className="reason-list">{assessment.uncertain_requirements.map(reason=><li key={reason}>{reason}</li>)}</ul><Link className="text-link" to="/profile">Review candidate evidence <ArrowRight size={14}/></Link></>}
            {[...assessment.preference_suitability.mismatches,...assessment.preference_suitability.uncertain].map(reason=><div key={reason} className="notice warn">{reason}</div>)}
            <h3 className="section-title">Score breakdown</h3><div className="quick-facts">{Object.entries(assessment.score.components).map(([key,value])=><div key={key} title={value.reason}><span>{label(key)}</span><strong>{value.score??'—'} · +{value.contribution.toFixed(1)}</strong></div>)}</div>
          </>}
        </div></Panel>
        {assessment&&<>
          <Panel title="Skills and projects"><div className="panel-body"><h3 className="section-title">Matched skills</h3><div className="tag-list">{assessment.skill_evidence.matched.map(skill=><span key={skill} className="tag">{skill}</span>)}</div>
            <h3 className="section-title">Missing skill evidence</h3><ul className="reason-list">{assessment.skill_evidence.missing_groups.map((group,index)=><li key={index}>{group.join(' or ')}</li>)}</ul>
            <h3 className="section-title">Related technologies</h3><ul className="reason-list">{Object.entries(assessment.skill_evidence.related).map(([key,values])=><li key={key}>{key}: {values.join(', ')}</li>)}</ul>
            <h3 className="section-title">Relevant projects</h3><ul className="reason-list">{assessment.relevant_projects.map((project,index)=><li key={index}>{project.name||'Resume project evidence'} · {project.matched_topics.join(', ')}</li>)}</ul>
            <h3 className="section-title">Experience alignment</h3><RequirementRows items={assessment.requirements.filter(item=>item.kind==='experience')}/>
          </div></Panel>
          <Panel title="Resume recommendation"><div className="panel-body">{assessment.recommended_resume?<><strong>{assessment.recommended_resume.name}</strong><p>{assessment.recommended_resume.explanation}</p><p className="score">{assessment.recommended_resume.score} evidence score{assessment.alternative_resume_score!=null?' · '+assessment.alternative_resume_score+' alternative':''}</p></>:<p className="muted">No resume selected for this decision.</p>}{assessment.resume_assessments.map(item=><div className="subcard" key={item.id}><strong>{item.name} · {item.score}</strong>{item.missing_evidence?.length>0&&<p>Missing evidence: {item.missing_evidence.map(label).join(', ')}</p>}</div>)}</div></Panel>
        </>}
      </div>
    </div></div>
  </>
}

