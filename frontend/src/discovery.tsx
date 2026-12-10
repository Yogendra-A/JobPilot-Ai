import { useEffect, useRef, useState, type FormEvent } from 'react'
import { api, json, type Assessment } from './api'
import { Badge, Button, ErrorNotice, ExternalLink, label, Loading, Modal, PageHeader, Panel, SelectField } from './ui'

type Provider = 'freehire'|'hiringant'
type Agent = {provider:Provider; name:string; availability:string; authentication:string; restriction:string|null; manual_search:boolean}
type Job = {provider:Provider; provider_id:string; title:string|null; company:string|null; location:string|null;
  source_url:string|null; application_url:string|null; vacancy_status:string; possible_duplicates:string[]}
type Run = {provider:Provider; status:string; count:number; duration_seconds:number; reported_total:number|null;
  total_is_lower_bound:boolean; has_more:boolean|null; error:{code:string; retry_after:number|null}|null; jobs:Job[]}
type Detail = {job:Job; description:string|null; assessment:(Assessment['assessment'] & {eligibility:string})|null}

export function DiscoveryPage() {
  const [agents, setAgents] = useState<Agent[]>([])
  const [query, setQuery] = useState('AI Engineer')
  const [city, setCity] = useState('')
  const [workMode, setWorkMode] = useState('')
  const [runs, setRuns] = useState<Run[]>([])
  const [running, setRunning] = useState<Provider|'both'|null>(null)
  const [error, setError] = useState<unknown>(null)
  const [detail, setDetail] = useState<Detail|null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState<unknown>(null)
  const requests = useRef<{search?:AbortController; detail?:AbortController}>({})

  useEffect(() => {
    const status = new AbortController()
    const pending = requests.current
    void api<Agent[]>('/discovery/agents', { signal: status.signal }).then(setAgents).catch(failure => {
      if (!status.signal.aborted) setError(failure)
    })
    return () => { status.abort(); pending.search?.abort(); pending.detail?.abort() }
  }, [])

  async function search(event:FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const button = (event.nativeEvent as SubmitEvent).submitter as HTMLButtonElement|null
    const provider = button?.value as Provider|'both'|undefined
    if (!provider || running) return
    const request = new AbortController()
    requests.current.search = request
    setRunning(provider)
    setRuns([])
    setError(null)
    try {
      const result = await api<{agents:Run[]}>('/discovery/search', {
        ...json('POST', {provider, query, city:city.trim() || null, work_mode:workMode || null}), signal:request.signal,
      })
      if (!request.signal.aborted) {
        setRuns(result.agents)
        const status = await api<Agent[]>('/discovery/agents', {signal:request.signal}).catch(() => null)
        if (status && !request.signal.aborted) setAgents(status)
      }
    } catch (failure) {
      if (!request.signal.aborted) setError(failure)
    } finally {
      if (!request.signal.aborted) setRunning(null)
    }
  }

  async function inspect(job:Job) {
    const request = new AbortController()
    requests.current.detail = request
    setDetailLoading(true)
    setDetailError(null)
    try {
      const result = await api<Detail>('/discovery/details', {
        ...json('POST', {provider:job.provider, job_id:job.provider_id}), signal:request.signal,
      })
      if (!request.signal.aborted) setDetail(result)
    } catch (failure) {
      if (!request.signal.aborted) setDetailError(failure)
    } finally {
      if (!request.signal.aborted) setDetailLoading(false)
    }
  }

  return <>
    <PageHeader title="Discovery Agents" description="Search either provider or both. Results stay on this page until you clear them, start another search, or leave."/>
    <div className="stack">
    <Panel title="Manual search">
      <div className="panel-body">
      <form onSubmit={search}>
        <div className="filters">
          <label className="field"><span>Job title</span><input required maxLength={120} value={query} onChange={event=>setQuery(event.target.value)}/></label>
          <label className="field"><span>City</span><input maxLength={80} placeholder="Bengaluru or Chennai" value={city} onChange={event=>setCity(event.target.value)}/></label>
          <SelectField name="Work mode" value={workMode} options={['remote','hybrid','onsite']} onChange={setWorkMode}/>
        </div>
        <div className="actions">
          {agents.map(agent=><Button key={agent.provider} type="submit" value={agent.provider} disabled={!!running || detailLoading || !agent.manual_search}>Run {agent.name}</Button>)}
          <Button kind="primary" type="submit" value="both" disabled={!!running || detailLoading || agents.filter(agent=>agent.manual_search).length!==2}>Run both</Button>
          <Button disabled={!runs.length || !!running || detailLoading} onClick={()=>{setRuns([]);setDetailError(null)}}>Clear results</Button>
        </div>
      </form>
      <p>HiringAnt searches one page at a time. A remote search without a city is worldwide.</p>
      <ErrorNotice error={error}/>
      </div>
    </Panel>
    {agents.map(agent=>{
      const run = runs.find(item=>item.provider===agent.provider)
      return <Panel key={agent.provider} title={agent.name} aside={<Badge value={agent.availability}/>}>
        <div className="panel-body">
        <p>{agent.authentication==='public'?'Public access · No sign-in':'Existing Freehire credentials'}</p>
        {agent.restriction&&<p>{agent.restriction}</p>}
        {(running===agent.provider || running==='both') && !run && <Loading text="Searching…"/>}
        {run&&<>
          <p role="status">{label(run.status)} · {run.count} jobs · {run.duration_seconds} s
            {run.reported_total!==null&&` · ${run.total_is_lower_bound?'At least ':''}${run.reported_total} reported`}
            {run.has_more&&' · More results reported by provider'}</p>
          {run.error&&<p role="alert">{label(run.error.code)}{run.error.retry_after!==null&&` · Try again after ${run.error.retry_after} s`}</p>}
          {run.jobs.length>0&&<ul className="stack">{run.jobs.map(job=><li key={job.provider_id} className="subcard">
            <strong>{job.title||'Title unavailable'}</strong> · {job.company||'Employer unknown'} · {job.location||'Location unknown'}
            <div>Vacancy status: {label(job.vacancy_status)}{job.possible_duplicates.length>0&&' · Possible duplicate across providers'}</div>
            <div className="actions"><ExternalLink url={job.source_url}>View listing</ExternalLink>
              {job.application_url!==job.source_url&&<ExternalLink url={job.application_url}/>}
              <Button disabled={detailLoading || !!running} onClick={()=>void inspect(job)}>Details and local match</Button></div>
          </li>)}</ul>}
        </>}
        </div>
      </Panel>
    })}
    <ErrorNotice error={detailError}/>
    {detailLoading&&<Loading text="Loading job details and assessing locally…"/>}
    {detail&&<Modal title={detail.job.title||'Job details'} onClose={()=>setDetail(null)}>
      <p>{detail.job.company||'Employer unknown'} · {detail.job.location||'Location unknown'}</p>
      <p>Vacancy status: {label(detail.job.vacancy_status)}</p>
      <h3>Local match</h3>
      {detail.assessment ? <>
      <p>{label(detail.assessment.eligibility)} · {label(detail.assessment.preference_suitability.status)}
        {detail.assessment.score.score!==null&&` · Score ${detail.assessment.score.score}`}</p>
      {detail.assessment.recommended_resume&&<p>Recommended resume: {detail.assessment.recommended_resume.name}</p>}
      <ul>{[...detail.assessment.hard_failures,...detail.assessment.uncertain_requirements].map(reason=><li key={reason}>{reason}</li>)}</ul>
      </> : <p role="alert">Local matching was unavailable for this job.</p>}
      <h3>Description</h3><p className="description">{detail.description||'Full description unavailable.'}</p>
      <ExternalLink url={detail.job.application_url}/>
    </Modal>}
    </div>
  </>
}
