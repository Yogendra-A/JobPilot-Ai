import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { AlertTriangle, Radar, Search, ShieldCheck } from 'lucide-react'
import { api, isRunning, json, POLL_MS, type MatchRun, type SearchConfig, type SearchRun, type SearchStarted, type SettingsData } from './api'
import { Badge, Button, dateText, ErrorNotice, label, Loading, Modal, Panel, SelectField } from './ui'

export const windows:[string,string][]=[['1','Last 24 hours (unsupported)'],['3','Last 3 days'],['7','Last 7 days'],['14','Last 14 days'],['30','Last 30 days']]
export const split=(value:string)=>[...new Set(value.split(/[,\n]+/).map(item=>item.trim()).filter(Boolean))]
export const workModes=['onsite','hybrid','remote']
export const employment=['full_time','internship','contract','part_time']
const seniorities=['intern','junior']
export function OptionGroup({title,options,selected,onChange}:{title:string;options:string[];selected:string[];onChange:(values:string[])=>void}) {
  return <fieldset className="option-group"><legend>{title}</legend>{options.map(option=><label key={option} className="field-check"><input type="checkbox" checked={selected.includes(option)} onChange={event=>onChange(event.target.checked?[...selected,option]:selected.filter(item=>item!==option))}/>{label(option)}</label>)}</fieldset>
}
export function RunSummary({run,compact=false}:{run:SearchRun;compact?:boolean}) {
  const facts=[['Retrieved',run.retrieved],['Inserted',run.inserted],['Updated',run.updated],['Duplicates',run.duplicates],['Failed',run.failed],['Vacancies verified',run.vacancies_verified]]
  return <div className="panel-body">
    <div className="detail-meta"><Badge value={run.status}/><span className="tag">{run.integration_source==='freehire_mcp'?'Freehire MCP':run.integration_source==='freehire_rest'?'Freehire REST fallback':label(run.integration_source)}</span>{run.duration_seconds!=null&&<span className="tag">{run.duration_seconds.toFixed(2)} s</span>}</div>
    {isRunning(run.status)&&<p role="status" className="muted">Checking status every 2 seconds. Counts update as the backend reports them.</p>}
    <div className="run-facts">{facts.map(([name,value])=><div key={name}><span>{name}</span><strong>{value}</strong></div>)}</div>
    {run.error_summary&&<div className="notice error">{run.error_summary}</div>}
    {run.ignored_params.length>0&&<div className="notice warn">Ignored parameters: {run.ignored_params.join(', ')}</div>}
    {run.capped&&<div className="notice warn"><AlertTriangle size={16}/>A configured page limit capped this search.</div>}
    {(run.total_is_lower_bound||run.queries.some(query=>query.total_is_lower_bound))&&<div className="notice warn">One or more reported totals are lower bounds.</div>}
    {!compact&&<><div className="quick-facts"><div><span>Started</span><strong>{dateText(run.started_at,true)}</strong></div><div><span>Completed</span><strong>{dateText(run.completed_at,true)}</strong></div><div><span>Reported total</span><strong>{run.total_reported==null?'See individual queries':(run.total_is_lower_bound?'At least ':'')+run.total_reported}</strong></div><div><span>Failed requests</span><strong>{run.request_failures}</strong></div></div>
      {run.queries.length>0&&<><h3 className="section-title">Query results</h3><div className="table-wrap"><table className="table"><thead><tr><th>Query</th><th>Status</th><th>Reported</th><th>Retrieved</th></tr></thead><tbody>{run.queries.map((query,index)=><tr key={index}><td>{String(query.parameters.query??'')}<small>{query.parameters.countries?'Remote India':Array.isArray(query.parameters.cities)?query.parameters.cities.join(', '):''}</small></td><td><Badge value={query.status}/></td><td>{query.total==null?'—':(query.total_is_lower_bound?'≥ ':'')+query.total}{query.capped?' · capped':''}</td><td>{query.retrieved}</td></tr>)}</tbody></table></div></>}
      <details className="subcard"><summary>Search configuration</summary><pre className="code-block">{JSON.stringify(run.configuration,null,2)}</pre></details>
    </>}
  </div>
}
export function useSearchRun(id:number|null) {
  return useQuery({queryKey:['search-run',id],queryFn:({signal})=>api<SearchRun>('/search-runs/'+id,{signal}),enabled:!!id,staleTime:0,
    refetchIntervalInBackground:true,
    refetchInterval:query=>query.state.status==='error'||(query.state.data&&!isRunning(query.state.data.status))?false:POLL_MS})
}
export function useJobActions(jobId?:number) {
  const client=useQueryClient()
  const refresh=()=>void client.invalidateQueries()
  const evaluate=useMutation({mutationFn:()=>api<MatchRun>(jobId?'/matches/evaluate':'/matches/evaluate-all',json('POST',jobId?{job_id:jobId}:undefined)),onSuccess:refresh})
  const verify=useMutation({mutationFn:()=>api<{verified:number;unverified:number;errors:string[]}>('/dashboard/verify-vacancies',json('POST',jobId?{job_id:jobId}:{limit:20})),onSuccess:refresh})
  return {evaluate,verify}
}
export function JobActions({jobId,running=false}:{jobId?:number;running?:boolean}) {
  const {evaluate,verify}=useJobActions(jobId)
  return <><div className="actions wrap"><Button disabled={running||verify.isPending||evaluate.isPending} onClick={()=>evaluate.mutate()}><Radar size={16}/>{evaluate.isPending?'Evaluating…':jobId?'Evaluate job':'Evaluate Jobs'}</Button><Button disabled={running||verify.isPending} onClick={()=>verify.mutate()}><ShieldCheck size={16}/>{verify.isPending?'Verifying…':'Verify Vacancy Status'}</Button></div>
    <ErrorNotice error={evaluate.error||verify.error}/>{evaluate.data&&<div className="notice good" role="status">{evaluate.data.evaluated} evaluated · {evaluate.data.reused} reused · {evaluate.data.failed} failed</div>}
    {verify.data&&<div className={'notice '+(verify.data.errors.length?'warn':'good')} role="status">{verify.data.verified} verified · {verify.data.unverified} unverified {verify.data.errors.join(' ')}</div>}</>
}
export function SearchDialog({onClose,onStart,blocked}:{onClose:()=>void;onStart:(id:number,combine:boolean)=>void;blocked:boolean}) {
  const settings=useQuery({queryKey:['settings'],queryFn:()=>api<SettingsData>('/dashboard/settings')})
  return <Modal title="Find Jobs" onClose={onClose}>{settings.isPending?<Loading/>:settings.isError?<ErrorNotice error={settings.error} retry={()=>void settings.refetch()}/>:settings.data&&<SearchForm config={settings.data.search} onClose={onClose} onStart={onStart} blocked={blocked}/>}</Modal>
}
export function SearchForm({config,onClose,onStart,blocked}:{config:SearchConfig;onClose:()=>void;onStart:(id:number,combine:boolean)=>void;blocked:boolean}) {
  const [values,setValues]=useState(config)
  const [roles,setRoles]=useState(config.roles.join(', '))
  const [cities,setCities]=useState(config.cities.join(', '))
  const [combine,setCombine]=useState(false)
  const submitted=useRef(false)
  const start=useMutation({mutationFn:(payload:SearchConfig)=>api<SearchStarted>('/jobs/ingest',json('POST',payload)),
    onSuccess:result=>onStart(result.run_id,combine),onError:()=>{submitted.current=false}})
  const set=<K extends keyof SearchConfig>(key:K,value:SearchConfig[K])=>setValues(prev=>({...prev,[key]:value}))
  function submit(event:FormEvent) {
    event.preventDefault()
    if(blocked||submitted.current||!split(roles).length||(!split(cities).length&&!values.remote_india)||!values.employment_types.length||!values.seniority.length) return
    submitted.current=true
    start.mutate({...values,roles:split(roles),cities:split(cities)})
  }
  return <form className="dialog-body" onSubmit={submit}>
    <ErrorNotice error={start.error}/>
    {blocked&&<div className="notice warn">A discovery run is already in progress.</div>}
    <div className="form-grid">
      <label className="field wide"><span>Target role groups</span><textarea required rows={2} value={roles} onChange={e=>setRoles(e.target.value)}/><span className="hint">Separate roles with commas. Freehire searches them in groups of up to five.</span></label>
      <label className="field wide"><span>Preferred cities</span><input value={cities} onChange={e=>setCities(e.target.value)}/></label>
      <label className="field-check wide"><input type="checkbox" checked={values.remote_india} onChange={e=>set('remote_india',e.target.checked)}/> Include Remote India</label>
      <div className="wide"><OptionGroup title="Work modes (all if unset)" options={workModes} selected={values.work_modes||[]} onChange={ids=>set('work_modes',ids.length?ids:null)}/></div>
      <div className="wide"><OptionGroup title="Employment types" options={employment} selected={values.employment_types} onChange={ids=>set('employment_types',ids)}/></div>
      <div className="wide"><OptionGroup title="Seniority" options={seniorities} selected={values.seniority} onChange={ids=>set('seniority',ids)}/></div>
      <label className="field"><span>Posting window</span><select value={values.posted_within_days} onChange={e=>set('posted_within_days',+e.target.value)}>{windows.map(([id,text])=><option key={id} value={id} disabled={id==='1'}>{text}</option>)}</select></label>
      <label className="field"><span>Page size</span><input type="number" required min="1" max="100" value={values.page_size} onChange={e=>set('page_size',+e.target.value)}/></label>
      <label className="field"><span>Maximum pages</span><input type="number" required min="1" max="20" value={values.max_pages} onChange={e=>set('max_pages',+e.target.value)}/></label>
      <label className="field-check"><input type="checkbox" checked={combine} onChange={e=>setCombine(e.target.checked)}/> Evaluate after search</label>
    </div>
    <div className="form-actions"><Button onClick={onClose}>Cancel</Button><Button type="submit" kind="primary" disabled={blocked||start.isPending||!split(roles).length||(!split(cities).length&&!values.remote_india)||!values.employment_types.length||!values.seniority.length}><Search size={16}/>{start.isPending?'Starting…':'Start search'}</Button></div>
  </form>
}
export function ActiveRun({id,combine,onStatus}:{id:number;combine:boolean;onStatus:(status:string)=>void}) {
  const run=useSearchRun(id)
  const client=useQueryClient()
  const handled=useRef('')
  const notified=useRef('')
  const {evaluate}=useJobActions()
  const mutate=evaluate.mutate
  useEffect(()=>{
    if(!run.data) return
    const key=String(run.data.id)+':'+run.data.status
    if(notified.current!==key){notified.current=key;onStatus(run.data.status)}
    if(isRunning(run.data.status)||handled.current===key) return
    handled.current=key
    for (const group of ['overview','jobs','runs','matches','job']) void client.invalidateQueries({queryKey:[group]})
    if(combine&&['completed','partial','degraded'].includes(run.data.status)) mutate()
  },[run.data,onStatus,client,combine,mutate])
  return <Panel title={'Discovery run #'+id} aside={<Link className="text-link" to={'/history/'+id}>Run details</Link>}>
    {run.isPending?<Loading text="Loading run status…"/>:run.isError?<ErrorNotice error={run.error} retry={()=>void run.refetch()}/>:run.data&&<RunSummary run={run.data} compact/>}
    {combine&&evaluate.isPending&&<Loading text="Evaluating jobs…"/>}{combine&&evaluate.data&&<div className="notice good">{evaluate.data.evaluated} jobs evaluated · {evaluate.data.reused} reused</div>}<ErrorNotice error={evaluate.error}/>
  </Panel>
}
export function ToggleFilter({name,value,options,onChange}:{name:string;value:string;options:string[];onChange:(value:string)=>void}) {
  return <SelectField name={name} value={value} options={options} onChange={onChange}/>
}

