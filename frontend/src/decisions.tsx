import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useLocation } from 'react-router-dom'
import { ArrowRight, ArrowUpRight, ClipboardCheck } from 'lucide-react'
import { api, queryPath, type Assessment, type Match, type Overview, type Page } from './api'
import { RequirementRows } from './jobs'
import { Badge, dateText, Empty, ErrorNotice, ExternalLink, label, Loading, PageHeader, Pagination, Panel, SelectField } from './ui'

type Mode='recommendations'|'review'|'skipped'
type Decision=Match & {employment_type:string|null; posted_at:string|null; application_url:string|null; reasons:string[]; assessment:Pick<Assessment['assessment'],'hard_failures'|'uncertain_requirements'|'preference_suitability'|'vacancy'|'requirements'|'recommended_resume'>&{matched_skills:string[]}}
const texts={
  recommendations:['Recommendations','Current, open vacancies that pass eligibility and align with your preferences.'],
  review:['Manual Review','Verify uncertain requirements before treating these jobs as recommendations.'],
  skipped:['Skipped Jobs','Inspect confirmed failures, preference mismatches and closed vacancies.'],
}
const groups:Record<Mode,[string,string][]>={
  recommendations:[],
  review:[['education','Education or enrollment'],['skills','Skills or projects'],['experience','Experience'],['availability','Location or availability'],['freshness','Vacancy freshness'],['other','Other uncertainty']],
  skipped:[['eligibility','Confirmed eligibility failure'],['preferences','Preference mismatch'],['unpaid','Explicitly unpaid internship'],['closed','Closed or expired vacancy'],['other','Other skip reason']],
}
const sectionFor=(reasons:string[])=>reasons.includes('education')?'education':reasons.includes('experience')?'experience':reasons.includes('skills')?'skills':'personal'

export function Decisions({mode}:{mode:Mode}) {
  const [reason,setReason]=useState('')
  const [sort,setSort]=useState('score')
  const [company,setCompany]=useState('')
  const [offset,setOffset]=useState(0)
  const location=useLocation()
  const path=queryPath('/dashboard/decisions',{mode,reason,sort,company,offset,limit:10})
  const query=useQuery({queryKey:['matches','decisions',path],queryFn:({signal})=>api<Page<Decision>>(path,{signal})})
  const overview=useQuery({queryKey:['overview'],queryFn:()=>api<Overview>('/dashboard/overview'),enabled:mode==='recommendations' && query.data?.total===0})
  return <>
    <PageHeader title={texts[mode][0]} description={texts[mode][1]}/>
    <Panel><div className="filters">
      <label className="field"><span>Company</span><input value={company} onChange={event=>{setCompany(event.target.value);setOffset(0)}} placeholder="Filter by company"/></label>
      {groups[mode].length>0&&<SelectField name={mode==='review'?'Review reason':'Skip reason'} value={reason} options={groups[mode]} onChange={value=>{setReason(value);setOffset(0)}}/>}
      <SelectField name="Sort by" value={sort} empty="" options={ [['score','Match score'],['recent','Recently posted'],['company','Company']] } onChange={value=>{setSort(value);setOffset(0)}}/>
    </div></Panel>
    <div className="stack mt-3">
      {query.isPending?<Loading/>:query.isError?<ErrorNotice error={query.error} retry={()=>void query.refetch()}/>:query.data?.items.length?<>
        <div className="list-cards">{query.data.items.map(item=>{
          const result=item.assessment
          const messages=mode==='skipped'?[...result.hard_failures,...result.preference_suitability.mismatches,...result.vacancy.warnings]:
            mode==='review'?[...result.uncertain_requirements,...result.preference_suitability.uncertain,...result.vacancy.warnings]:result.matched_skills.length?['Matched skills: '+result.matched_skills.slice(0,8).join(', ')]:[]
          return <Panel key={item.id} className="list-card"><div className="panel-body">
            <div className="grow"><div className="detail-meta"><Badge value={item.eligibility}/><Badge value={item.vacancy_status}/><span className="tag">{label(item.employment_type)}</span>{item.reality&&<Badge value={item.reality}/>}</div>
              <h2><Link className="row-link" to={'/jobs/'+item.job_id} state={{back:location.pathname}}>{item.title}</Link></h2>
              <p>{item.company} · {item.location||'Location unavailable'} · {dateText(item.posted_at)}</p>
              <ul className="reason-list">{[...new Set(messages)].slice(0,5).map(message=><li key={message}>{message}</li>)}</ul>
              {mode!=='recommendations'&&<div className="tag-list">{groups[mode].filter(([key])=>item.reasons.includes(key)).map(([key,name])=><span className="tag" key={key}>{name}</span>)}</div>}
              {result.recommended_resume&&<p>Suggested resume <strong>{result.recommended_resume.name}</strong></p>}
              {result.requirements.length>0&&<details className="mt-2"><summary>Requirement evidence and candidate values</summary><RequirementRows items={result.requirements}/></details>}
              {mode==='review'&&<p><Link className="text-link" to={'/profile?section='+sectionFor(item.reasons)}>Verify candidate information <ArrowRight size={14}/></Link>{item.reasons.includes('freshness')?' or check vacancy status from the job details.':''}</p>}
            </div><div className="actions"><strong className="score">{item.overall_score==null?'No score':item.overall_score+' / 100'}</strong><Link className="btn secondary" to={'/jobs/'+item.job_id} state={{back:location.pathname}}>Details <ArrowRight size={15}/></Link><Link className="btn secondary" to={"/tracker?job="+item.job_id}>Track application</Link><Link className="btn secondary" to={"/research?job="+ item.job_id}>Recruiter discovery</Link>{mode==='recommendations'&&<ExternalLink url={item.application_url}>Apply <ArrowUpRight size={14}/></ExternalLink>}</div>
          </div></Panel>
        })}</div><Panel><Pagination total={query.data.total} offset={offset} limit={10} onChange={setOffset}/></Panel>
      </>:<Panel><Empty title={company||reason?'No results match these filters':mode==='recommendations'?'No current recommendations':mode==='review'?'No jobs waiting for manual review':'No skipped jobs'}>
        <ClipboardCheck className="mx-auto my-2 muted" size={23}/>
        {mode==='recommendations'&&overview.data&&<p>{overview.data.matching.assessed_jobs} evaluated · {overview.data.matching.disposition.REVIEW??0} waiting for review · {overview.data.matching.disposition.SKIP??0} skipped</p>}
        {mode==='recommendations'&&<p className="mt-2">Broaden your search or review missing candidate evidence.{overview.data?.profile.missing.length?' Some profile fields are incomplete.':''}</p>}
        <div className="actions justify-center mt-3"><Link className="btn primary" to={mode==='recommendations'?'/review':'/jobs'}>{mode==='recommendations'?'Open Manual Review':'Open Job Explorer'} <ArrowRight size={15}/></Link>{mode==='recommendations'&&<Link className="btn secondary" to="/profile">Review profile</Link>}</div>
      </Empty></Panel>}
    </div>
  </>
}

