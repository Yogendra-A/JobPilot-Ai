import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { ClipboardList, Download, LayoutGrid, List, Plus } from 'lucide-react'
import { api, json, queryPath, type Page } from './api'
import { Badge, Button, Empty, ErrorNotice, Loading, Modal, PageHeader, Pagination, Panel, SelectField, label } from './ui'
import { ApplicationForm, TransitionForm, dateDisplay, groups, statuses, trackerRoot, trackerStats, type Item, type Rate, type Statistics, type Task } from './tracker-shared'
import { TrackerDetail } from './tracker-detail'

export function TrackerPage(){
  const {id}=useParams()
  return id?<TrackerDetail key={id} id={Number(id)}/>:<Pipeline/>
}
function Pipeline(){
  const [searchParams,setParams]=useSearchParams()
  const navigate=useNavigate()
  const client=useQueryClient()
  const job=Number(searchParams.get('job'))||undefined
  const [create,setCreate]=useState(false)
  const [importing,setImporting]=useState(false)
  const [view,setView]=useState('board')
  const [q,setQ]=useState('')
  const [source,setSource]=useState('')
  const [status,setStatus]=useState('')
  const [priority,setPriority]=useState('')
  const [sort,setSort]=useState('recent')
  const [archive,setArchive]=useState(false)
  const [offset,setOffset]=useState(0)
  const [move,setMove]=useState<{item:Item;status:string}|null>(null)
  const query=useQuery({queryKey:['tracker','list',q,source,status,priority,sort,archive,offset],
    queryFn:()=>api<Page<Item>&{status_counts:Record<string,number>}>(queryPath(trackerRoot,{q,source,status,priority,sort,archived:String(archive),offset,limit:30}))})
  const exportCsv=useMutation({mutationFn:async()=>{
    const response=await fetch('/api/applications/export',{cache:'no-store'})
    if(!response.ok)throw new Error('The local CSV export failed.')
    const object=URL.createObjectURL(await response.blob())
    const link=document.createElement('a')
    link.href=object; link.download='jobpilot-applications.csv'; link.click()
    window.setTimeout(()=>URL.revokeObjectURL(object),1000)
  }})
  function close(){setCreate(false);if(job)setParams({})}
  function refresh(){void client.invalidateQueries({queryKey:['tracker']})}
  function filter(set:(value:string)=>void){return(value:string)=>{set(value);setOffset(0)}}
  const items=query.data?.items||[]
  return <>
    <PageHeader title="Applications" description="Track submissions, assessments, interviews, and follow-ups." actions={<>
      <Button onClick={()=>setImporting(true)}>Import CSV</Button><Button disabled={exportCsv.isPending} onClick={()=>exportCsv.mutate()}><Download size={16}/> Export CSV</Button>
      <Button kind="primary" onClick={()=>setCreate(true)}><Plus size={16}/> New application</Button></>}/>
    <ErrorNotice error={exportCsv.error}/>
    <Panel title="Career pipeline" aside={<div className="actions"><Button aria-pressed={view==='board'} onClick={()=>setView('board')}><LayoutGrid size={16}/> Board</Button><Button aria-pressed={view==='table'} onClick={()=>setView('table')}><List size={16}/> Table</Button></div>}>
      <div className="panel-body">
        <div className="filter-grid">
          <label className="field"><span>Search applications</span><input value={q} onChange={event=>filter(setQ)(event.target.value)} placeholder="Company or role"/></label>
          <label className="field"><span>Source</span><input value={source} onChange={event=>filter(setSource)(event.target.value)}/></label>
          <SelectField name="Status" value={status} options={statuses} onChange={filter(setStatus)}/>
          <SelectField name="Priority" value={priority} options={['low','normal','high']} onChange={filter(setPriority)}/>
          <SelectField name="Sort" value={sort} options={['recent','company','submitted']} empty="" onChange={filter(setSort)}/>
          <label className="field-check"><input type="checkbox" checked={archive} onChange={event=>{setArchive(event.target.checked);setOffset(0)}}/> Show archive</label>
        </div>
        <ErrorNotice error={query.error}/>
        {query.isPending?<Loading/>:query.data&&!items.length?<Empty title={archive?'No archived applications':'No applications found'}>{!archive&&<Button onClick={()=>setCreate(true)}>Add an application</Button>}</Empty>:query.data&&<>
          {view==='board'?<div className="pipeline-board">{groups.map(group=><section className="pipeline-lane" key={group.name} aria-label={group.name}>
            <h3>{group.name} <span className="tag">{items.filter(item=>group.statuses.includes(item.status)).length} shown / {group.statuses.reduce((sum,status)=>sum+(query.data.status_counts?.[status]||0),0)} total</span></h3>
            {items.filter(item=>group.statuses.includes(item.status)).map(item=><article className="subcard" key={item.id}>
              <Link className="row-link" to={'/tracker/'+item.id}>{item.title}</Link><p className="muted">{item.company}</p><Badge value={item.status}/>
              {!archive&&<SelectField name={'Move '+item.title} value="" options={item.allowed_statuses} empty="Change status…" onChange={value=>{if(value)setMove({item,status:value})}}/>}
            </article>)}
          </section>)}</div>:<div className="table-wrap"><table className="table"><thead><tr><th>Role</th><th>Company</th><th>Status</th><th>Source</th><th>Priority</th><th>Submitted</th></tr></thead><tbody>
            {items.map(item=><tr key={item.id}><td><Link className="row-link" to={'/tracker/'+item.id}>{item.title}</Link></td><td>{item.company}</td><td><Badge value={item.status}/></td><td>{item.source}</td><td>{label(item.priority)}</td><td>{item.application_date||'—'}</td></tr>)}
          </tbody></table></div>}
          <Pagination total={query.data.total} limit={30} offset={offset} onChange={setOffset}/>
        </>}
      </div>
    </Panel>
    <div className="detail-grid mt-3"><Tasks/><Analytics/></div>
    {(create||job)&&<ApplicationForm job={job} onClose={close} onSaved={item=>{refresh();void navigate('/tracker/'+item.id)}}/>}
    {move&&<TransitionForm item={move.item} initial={move.status} onClose={()=>setMove(null)} onSaved={()=>{setMove(null);refresh()}}/>}
    {importing&&<ImportDialog close={()=>setImporting(false)} onDone={refresh}/>}
  </>
}

function Tasks(){
  const [offset,setOffset]=useState(0)
  const [kind,setKind]=useState('')
  const [overdue,setOverdue]=useState(false)
  const q=useQuery({queryKey:['tracker','tasks',offset,kind,overdue],queryFn:()=>api<Page<Task>>(queryPath('/applications/tasks',{limit:12,offset,kind,overdue:overdue?'true':''}))})
  return <Panel title="Upcoming work" aside={<ClipboardList size={18}/>}><div className="panel-body">
    <div className="actions"><SelectField name="Task type" value={kind} options={['deadline','assessment','interview','followup','awaiting_response']} onChange={value=>{setKind(value);setOffset(0)}}/>
      <label className="field-check"><input type="checkbox" checked={overdue} onChange={event=>{setOverdue(event.target.checked);setOffset(0)}}/> Overdue only</label></div>
    <ErrorNotice error={q.error}/>
    {q.isPending?<Loading/>:q.data?.items.length?<><ul className="reason-list">{q.data.items.map((task,index)=><li key={index}>
      <Link className="text-link" to={'/tracker/'+task.application_id}>{task.company} · {task.name}</Link>{task.due&&<span> · {dateDisplay(task.due,task.timezone)}</span>}{task.overdue&&<Badge value="overdue"/>}
    </li>)}</ul><Pagination total={q.data.total} limit={12} offset={offset} onChange={setOffset}/></>:q.data&&<Empty title="No matching tasks"/>}
  </div></Panel>
}
function Analytics(){
  const client=useQueryClient()
  const stats=useQuery({queryKey:trackerStats,queryFn:()=>api<Statistics>('/applications/stats')})
  const [interval,setInterval]=useState('month')
  const setZone=useMutation({mutationFn:(timezone:string)=>api('/applications/settings',json('PATCH',{timezone})),
    onSuccess:()=>void client.invalidateQueries({queryKey:['tracker']})})
  const data=stats.data
  const counts=(values:Record<string,number>)=><ul className="reason-list">{Object.entries(values).map(([key,count])=><li key={key}>{key} · {count}</li>)}</ul>
  const rate=(rate:Rate)=>rate.rate==null?rate.count+' of '+rate.denominator+' · below reporting threshold':Math.round(rate.rate*100)+'% ('+rate.count+' of '+rate.denominator+')'
  return <Panel title="Application analytics"><div className="panel-body">
    <ErrorNotice error={stats.error||setZone.error}/>
    {stats.isPending?<Loading/>:data&&<>
      <form className="actions" key={data.timezone} onSubmit={event=>{event.preventDefault();setZone.mutate(String(new FormData(event.currentTarget).get('timezone')))}}><label className="field"><span>Display time zone</span><input name="timezone" required defaultValue={data.timezone}/></label><Button type="submit" disabled={setZone.isPending}>Save time zone</Button></form>
      {!data.submitted?<Empty title="No confirmed submissions yet"/>:<>
        <div className="quick-facts"><div><span>Submitted</span><strong>{data.submitted}</strong></div><div><span>Offers</span><strong>{data.offers}</strong></div><div><span>Rejections</span><strong>{data.rejections}</strong></div></div>
        <p>Recorded employer response: {rate(data.response)}</p><p>Without a recorded response: {data.response.uncaptured}</p>
        <p>Interview conversion: {rate(data.interview)}</p>
        <p>Mean recorded response time: {data.response_time.average_days==null?'Insufficient dated responses':data.response_time.average_days+' days'} ({data.response_time.samples} dated samples)</p>
        <SelectField name="Submission grouping" value={interval} options={['week','month']} empty="" onChange={setInterval}/>
        {counts(interval==='week'?data.by_week:data.by_month)}
        <details className="subcard"><summary>Sources, role categories, and locations</summary><h3>Sources</h3>{counts(data.by_source)}<h3>Role categories</h3>{counts(data.by_role)}<h3>Locations</h3>{counts(data.by_location)}</details>
      </>}
    </>}
  </div></Panel>
}
type ImportPlan={preview_id:string;ready:number;submissions:number;rows:{row:number;state:string;error?:string;company?:string;title?:string;existing_id?:number}[]}
function ImportDialog({close,onDone}:{close:()=>void;onDone:()=>void}){
  const [csv,setCsv]=useState('')
  const [confirm,setConfirm]=useState(false)
  const [confirmSubs,setConfirmSubs]=useState(false)
  const [fileError,setFileError]=useState<unknown>(null)
  const preview=useMutation({mutationFn:()=>api<ImportPlan>('/applications/import/preview',json('POST',{csv}))})
  const commit=useMutation({mutationFn:()=>api<{created:number}>('/applications/import/confirm',json('POST',{csv,preview_id:preview.data?.preview_id,confirm,confirm_submissions:confirmSubs})),onSuccess:onDone})
  return <Modal title="Import application CSV" onClose={close}><div className="dialog-body">
    <p>Required headers: company, title, source. Download the tracker export for the full template.</p>
    <label className="field"><span>CSV file</span><input type="file" accept=".csv,text/csv" onChange={async event=>{
      preview.reset();commit.reset();setConfirm(false);setConfirmSubs(false);setCsv('');setFileError(null)
      const file=event.target.files?.[0];if(!file)return
      if(file.size>2_000_000){setFileError(new Error('Choose a CSV smaller than 2 MB.'));return}
      try{setCsv(await file.text())}catch{setFileError(new Error('Could not read this file.'))}
    }}/></label>
    <ErrorNotice error={fileError||preview.error||commit.error}/>
    {commit.isSuccess?<p role="status">Imported {commit.data.created} applications.</p>:<>
      <Button disabled={!csv||preview.isPending} onClick={()=>preview.mutate()}>Preview import</Button>
      {preview.data&&<>
        <p>{preview.data.ready} ready to add. Duplicates and invalid rows will be skipped.</p>
        <div className="table-wrap import-preview"><table className="table"><thead><tr><th>Row</th><th>Application</th><th>Result</th></tr></thead><tbody>{preview.data.rows.map(row=><tr key={row.row}><td>{row.row}</td><td>{row.company} {row.title}</td><td>{label(row.state)} {row.error||''}{row.existing_id?' · #'+row.existing_id:''}</td></tr>)}</tbody></table></div>
        <label className="field-check"><input type="checkbox" checked={confirm} onChange={event=>setConfirm(event.target.checked)}/> Add ready rows</label>
        {!!preview.data.submissions&&<label className="field-check"><input type="checkbox" checked={confirmSubs} onChange={event=>setConfirmSubs(event.target.checked)}/> I confirm all {preview.data.submissions} historical submissions took place</label>}
        <Button kind="primary" disabled={!confirm||!preview.data.ready||(preview.data.submissions>0&&!confirmSubs)||commit.isPending} onClick={()=>commit.mutate()}>Confirm import</Button>
      </>}
    </>}
  </div></Modal>
}
