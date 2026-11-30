import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useOutletContext, useParams } from 'react-router-dom'
import { ArrowLeft, ArrowRight, Database, RefreshCw } from 'lucide-react'
import { api, json, queryPath, type Connection, type Page, type SearchRun, type SettingsData } from './api'
import { PreferenceEditor } from './candidate'
import { RunSummary, useSearchRun, windows } from './search'
import { Badge, Button, dateText, Empty, ErrorNotice, label, Loading, PageHeader, Pagination, Panel, SelectField } from './ui'

export function HistoryPage() {
  const {id}=useParams()
  return id?<RunDetail id={Number(id)}/>:<RunList/>
}
function RunList() {
  const [offset,setOffset]=useState(0)
  const query=useQuery({queryKey:['runs','history',offset],queryFn:()=>api<Page<SearchRun>>(queryPath('/search-runs',{limit:12,offset}))})
  return <>
    <PageHeader title="Search History" description="Inspect persisted Freehire search runs, limits, and partial failures."/>
    <Panel title="Discovery runs">{query.isPending?<Loading/>:query.isError?<ErrorNotice error={query.error} retry={()=>void query.refetch()}/>:query.data&&<>
      {query.data.items.length?<div className="table-wrap"><table className="table"><thead><tr><th>Run</th><th>Started</th><th>Status</th><th>Source</th><th>Retrieved</th><th>Inserted</th><th>Updated</th><th>Failed</th><th>Duration</th><th>Limits</th></tr></thead><tbody>
        {query.data.items.map(run=><tr key={run.id}><td><Link className="row-link" to={'/history/'+run.id}>Search #{run.id}</Link></td><td>{dateText(run.started_at,true)}</td><td><Badge value={run.status}/></td><td>{run.integration_source==='freehire_mcp'?'Freehire MCP':label(run.integration_source)}</td><td>{run.retrieved}</td><td>{run.inserted}</td><td>{run.updated}</td><td>{run.failed}</td><td>{run.duration_seconds==null?'—':run.duration_seconds.toFixed(1)+' s'}</td><td>{run.capped?'Page capped ':''}{run.total_is_lower_bound||run.queries.some(item=>item.total_is_lower_bound)?'Lower bound':''}{!run.capped&&!run.total_is_lower_bound&&!run.queries.some(item=>item.total_is_lower_bound)?'—':''}</td></tr>)}
      </tbody></table></div>:<Empty title="No search runs yet"><Link to="/jobs?find=1">Find jobs to start a run</Link></Empty>}
      <Pagination total={query.data.total} limit={12} offset={offset} onChange={setOffset}/>
    </>}</Panel>
  </>
}
function RunDetail({id}:{id:number}) {
  const query=useSearchRun(id)
  return <>
    <Link className="back" to="/history"><ArrowLeft size={15}/> Search History</Link>
    <PageHeader title={'Search #'+id} description="Review the result of each query and the saved discovery counts." actions={<Link className="btn primary" to={'/jobs?run_id='+id}>View discovered jobs <ArrowRight size={15}/></Link>}/>
    <Panel title="Run details">{query.isPending?<Loading/>:query.isError?<ErrorNotice error={query.error} retry={()=>void query.refetch()}/>:query.data&&<RunSummary run={query.data}/>}</Panel>
  </>
}
export function SettingsPage() {
  const {dark,setDark}=useOutletContext<{dark:boolean;setDark:(value:boolean)=>void}>()
  const settings=useQuery({queryKey:['settings'],queryFn:()=>api<SettingsData>('/dashboard/settings')})
  const connection=useQuery({queryKey:['connection'],queryFn:()=>api<Connection>('/integrations/freehire/status'),staleTime:60_000})
  return <>
    <PageHeader title="Settings" description="Manage local search defaults, scoring weights, and display preferences."/>
    <div className="settings-grid">
      <Panel title="Freehire connection" aside={<Badge value={connection.data?.status||(connection.isError?'Unavailable':'Checking')}/>}>
        <div className="panel-body"><ErrorNotice error={connection.error}/><p>{connection.data?.detail||'Requesting the integration status.'}</p>
          <div className="quick-facts"><div><span>Discovered tools</span><strong>{connection.data?.tool_count??'—'}</strong></div><div><span>Diagnostic REST fallback</span><strong>{settings.data?(settings.data.rest_fallback?'Explicitly enabled':'Disabled'):'—'}</strong></div></div>
          <p className="tiny mt-2">Dashboard discovery uses MCP. The local FREEHIRE_ALLOW_REST_FALLBACK setting applies to opted-in diagnostics.</p>
          <Button className="mt-3" disabled={connection.isFetching} onClick={()=>void connection.refetch()}><RefreshCw size={15}/> Check connection</Button>
        </div>
      </Panel>
      <Panel title="Appearance and storage" aside={<Database size={17} className="muted"/>}><div className="panel-body">
        <SelectField name="Color theme" value={dark?'dark':'light'} empty="" options={['light','dark']} onChange={value=>setDark(value==='dark')}/>
        <div className="quick-facts mt-3"><div><span>Catalog database</span><strong>data/database/jobpilot.db</strong></div><div><span>Resume storage</span><strong>data/resumes</strong></div><div><span>Browser preference</span><strong>Theme only</strong></div></div>
      </div></Panel>
      {settings.isPending?<Loading/>:settings.isError?<ErrorNotice error={settings.error}/>:settings.data&&<><SearchDefaults initial={settings.data}/><ScoreWeights initial={settings.data}/></>}
      <div className="col-span-full"><PreferenceEditor/></div>
    </div>
  </>
}
function SearchDefaults({initial}:{initial:SettingsData}) {
  const client=useQueryClient()
  const [settings,setSettings]=useState(()=>({
    posted_within_days:initial.search.posted_within_days,page_size:initial.search.page_size,max_pages:initial.search.max_pages,detail_concurrency:initial.search.detail_concurrency,
  }))
  const save=useMutation({mutationFn:()=>api<SettingsData>('/dashboard/settings',json('PATCH',settings)),onSuccess:data=>client.setQueryData(['settings'],data)})
  function submit(e:FormEvent){e.preventDefault();save.mutate()}
  return <Panel title="Search defaults"><form className="panel-body" onSubmit={submit}><ErrorNotice error={save.error}/>{save.isSuccess&&<div className="notice good" role="status">Search defaults saved.</div>}
    <div className="form-grid"><SelectField name="Default posting window" value={String(settings.posted_within_days)} options={windows.slice(1)} empty="" onChange={value=>setSettings({...settings,posted_within_days:+value})}/>
      {([{key:'page_size',min:1,max:100},{key:'max_pages',min:1,max:20},{key:'detail_concurrency',min:1,max:4}] as const).map(item=><label key={item.key} className="field"><span>{label(item.key)}</span><input type="number" required min={item.min} max={item.max} value={settings[item.key]} onChange={e=>setSettings({...settings,[item.key]:+e.target.value})}/></label>)}</div>
    <div className="form-actions"><Button type="submit" kind="primary" disabled={save.isPending}>Save search defaults</Button></div>
  </form></Panel>
}
function ScoreWeights({initial}:{initial:SettingsData}) {
  const client=useQueryClient()
  const [weights,setWeights]=useState(initial.weights)
  const total=Object.values(weights).reduce((sum,value)=>sum+value,0)
  const save=useMutation({mutationFn:()=>api<SettingsData>('/dashboard/settings',json('PATCH',{weights})),onSuccess:data=>{client.setQueryData(['settings'],data);void client.invalidateQueries()}})
  return <Panel title="Match score weights"><form className="panel-body" onSubmit={e=>{e.preventDefault();if(Math.abs(total-100)<.00001)save.mutate()}}>
    <ErrorNotice error={save.error}/>{save.isSuccess&&<div className="notice good" role="status">Weights saved. Reevaluate jobs to refresh stale scores.</div>}
    <div className="form-grid">{Object.entries(weights).map(([key,value])=><label className="field" key={key}><span>{label(key)} (%)</span><input type="number" required min="0" max="100" step="any" value={value} onChange={e=>setWeights({...weights,[key]:+e.target.value})}/></label>)}</div>
    <p className="tiny mt-3">Total {total.toFixed(1)}%. Weights must add up to 100.</p>
    <div className="form-actions"><Button type="submit" kind="primary" disabled={save.isPending||Math.abs(total-100)>.00001}>Save weights</Button></div>
  </form></Panel>
}

