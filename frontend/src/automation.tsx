import { useState } from 'react'
import { useMutation,useQuery,useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { api,json } from './api'
import { Badge,Button,Empty,ErrorNotice,Loading,PageHeader,Panel,SelectField,dateText,label } from './ui'

type Run={id:number;kind:string;status:string;started_at:string;result:Record<string,unknown>}
type Definition={name:string;kind:string;timezone:string;times:string[];weekdays:number[];enabled:boolean;catch_up:boolean}
type Schedule={id:number;next_at:string|null;definition:Definition}
type Notice={id:number;title:string;message:string;kind:string;target:string|null;read_at:string|null}
type Inbox={items:Notice[];unread:number}
type State={active:boolean;mode:string;next:string|null;latest:Run[];last_success:Run[];failed:Run[]}
type Settings={threshold:number;lead_hours:number[];manual_review:boolean;recommendations:boolean;reminders:boolean;overdue:boolean;date_only:boolean}
const kinds=['discovery','deadlines','followups','weekly']
const route='/automation'
const statusKey=['automation','status']
const inboxKey=['automation','inbox']
const refresh=8000
function useInbox(){return useQuery({queryKey:inboxKey,queryFn:()=>api<Inbox>('/notifications'),refetchInterval:refresh})}
function useStatus(){return useQuery({queryKey:statusKey,queryFn:()=>api<State>(route+'/status'),refetchInterval:refresh})}

export function AutomationSummary(){
  const state=useStatus()
  const inbox=useInbox()
  const latest=state.data?.latest[0]
  return <Panel title="Automation" className="mt-3" aside={<Link className="text-link" to="/automation">Open Automation</Link>}><div className="panel-body">
    <ErrorNotice error={state.error||inbox.error}/>
    {state.data&&<p>In-app scheduler {state.data.active?'active':'inactive'} · Next configured run {dateText(state.data.next,true)}</p>}
    {latest&&<p>Latest automated discovery {dateText(latest.started_at,true)} · {label(latest.status)}</p>}
    {!!state.data?.failed.length&&<p>Recent incomplete runs: {state.data.failed.length}</p>}
    <Link className="text-link" to="/notifications">Notifications{inbox.data?' · '+inbox.data.unread+' unread':''}</Link>
    {inbox.data?.items.filter(item=>item.kind==='recommendation').slice(0,3).map(item=><p key={item.id}>{item.title} · {item.message}</p>)}
  </div></Panel>
}

export function AutomationPage(){
  const client=useQueryClient()
  const state=useStatus()
  const schedules=useQuery({queryKey:['automation','schedules'],queryFn:()=>api<{items:Schedule[];presets:Definition[]}>(route+'/schedules')})
  const history=useQuery({queryKey:['automation','runs'],queryFn:()=>api<Run[]>(route+'/runs'),refetchInterval:refresh})
  const digests=useQuery({queryKey:['automation','digests'],queryFn:()=>api<{daily:{date:string;new:number;updated:number;review:number;skipped:number;run_ids:number[];recommendations:{job_id:number;title:string;company:string;overall_score:number}[];limitations:string[]}[]}>(route+'/digests')})
  const config=useQuery({queryKey:['automation','settings'],queryFn:()=>api<Settings>('/notifications/settings')})
  const [kind,setKind]=useState('discovery')
  const [selected,setSelected]=useState<number|null>(null)
  const [edit,setEdit]=useState<{id?:number;value:Definition}|null>(null)
  const update=useMutation({mutationFn:({path,method,data}:{path:string;method:string;data?:unknown})=>api(path,json(method,data)),
    onSuccess:()=>void client.invalidateQueries({queryKey:['automation']})})
  const run=useMutation({mutationFn:(id?:number)=>api<Run>(id?route+'/runs/'+id+'/retry':route+'/run-now',json('POST',id?undefined:{kind,bounded:true})),
    onSuccess:result=>{setSelected(result.id);void client.invalidateQueries({queryKey:['automation']})}})
  const active=run.isPending||history.data?.some(item=>item.status==='running')
  const current=history.data?.find(item=>item.id===selected)
  return <><PageHeader title="Automation" description="Schedule job discovery and local reminders." actions={<Link className="btn secondary" to="/notifications">Notification Center</Link>}/>
    <ErrorNotice error={state.error||schedules.error||history.error||update.error||run.error}/>
    <div className="detail-grid"><div className="stack">
      <Panel title="Scheduler"><div className="panel-body">
        {state.isPending?<Loading/>:state.data&&<><Badge value={state.data.active?'Active':'Inactive'}/><p>Mode: {state.data.mode}</p><p>Next configured run: {dateText(state.data.next,true)}</p>
          <p>Last successful execution: {dateText(state.data.last_success[0]?.started_at,true)}</p></>}
        <div className="actions"><SelectField name="Manual task" value={kind} options={kinds} empty="" onChange={setKind}/>
          <Button kind="primary" disabled={active} onClick={()=>run.mutate(undefined)}>Run now</Button></div>
        {run.isPending&&<Loading text="Waiting for the automation result…"/>}
        <Link className="text-link" to="/settings">Search preferences and posting window</Link>
      </div></Panel>
      <Panel title="Schedules"><div className="panel-body stack">
        {schedules.data?.items.map(item=><article className="subcard" key={item.id}><strong>{item.definition.name}</strong> <Badge value={item.definition.enabled?'Active':'Paused'}/>
          <p>{item.definition.times.join(', ')} · {item.definition.timezone} · next {dateText(item.next_at,true)}</p>
          <div className="actions"><Button onClick={()=>setEdit({id:item.id,value:item.definition})}>Edit schedule</Button>
            <Button disabled={update.isPending} onClick={()=>update.mutate({path:route+'/schedules/'+item.id,method:'PATCH',data:{...item.definition,enabled:!item.definition.enabled}})}>{item.definition.enabled?'Pause':'Enable'}</Button></div>
        </article>)}
        <SelectField name="Add schedule preset" value="" options={(schedules.data?.presets||[]).map(item=>[item.kind,item.name])}
          empty="Choose a disabled preset" onChange={key=>{const value=schedules.data?.presets.find(item=>item.kind===key);if(value)setEdit({value})}}/>
        {edit&&<form key={edit.id||edit.value.kind} className="form-grid" onSubmit={event=>{
          event.preventDefault()
          const values=new FormData(event.currentTarget)
          const data={...edit.value,name:String(values.get('name')),timezone:String(values.get('timezone')),
            times:String(values.get('times')).split(',').map(value=>value.trim()),weekdays:String(values.get('weekdays')).split(',').map(value=>Number(value.trim())),
            catch_up:values.has('catch_up')}
          update.mutate({path:route+'/schedules'+(edit.id?'/'+edit.id:''),method:edit.id?'PATCH':'POST',data},{onSuccess:()=>setEdit(null)})
        }}>
          <label className="field"><span>Name</span><input name="name" required defaultValue={edit.value.name}/></label>
          <label className="field"><span>IANA time zone</span><input name="timezone" required defaultValue={edit.value.timezone}/></label>
          <label className="field"><span>Times (HH:MM, comma-separated)</span><input name="times" required defaultValue={edit.value.times.join(', ')}/></label>
          <label className="field"><span>Weekdays (Monday 0 to Sunday 6)</span><input name="weekdays" required defaultValue={edit.value.weekdays.join(', ')}/></label>
          <label className="field-check"><input name="catch_up" type="checkbox" defaultChecked={edit.value.catch_up}/> Run one missed occurrence on restart</label>
          <div className="actions"><Button onClick={()=>setEdit(null)}>Cancel</Button><Button type="submit" disabled={update.isPending}>Save schedule</Button></div>
        </form>}
      </div></Panel>
      {config.data&&<Panel title="Notification preferences"><form className="panel-body form-grid" onSubmit={event=>{
        event.preventDefault()
        const fields=new FormData(event.currentTarget)
        const data={threshold:Number(fields.get('threshold')),lead_hours:String(fields.get('lead_hours')).split(',').filter(s=>s.trim()).map(Number),
          ...Object.fromEntries(['recommendations','manual_review','reminders','date_only','overdue'].map(key=>[key,fields.has(key)]))}
        update.mutate({path:'/notifications/settings',method:'PATCH',data})
      }}>
        <label className="field"><span>Match notification threshold</span><input name="threshold" type="number" min="0" max="100" required defaultValue={config.data.threshold}/></label>
        <label className="field"><span>Timed reminder lead hours</span><input name="lead_hours" defaultValue={config.data.lead_hours.join(', ')}/></label>
        {(['recommendations','manual_review','reminders','date_only','overdue'] as const).map(key=><label key={key} className="field-check"><input type="checkbox" name={key} defaultChecked={config.data[key]}/>{label(key)}</label>)}
        <Button type="submit" disabled={update.isPending}>Save preferences</Button>
      </form></Panel>}
    </div><Panel title="Execution history and digests"><div className="panel-body stack">
      <h3 className="section-title">Recent daily digests</h3>
      <ErrorNotice error={digests.error}/>
      {digests.data?.daily.slice(0,3).map(day=><article className="subcard" key={day.date}>
        <strong>{day.date}</strong><p>{day.new} new · {day.updated} updated · {day.recommendations.length} eligible recommendations</p>
        <p>{day.review} review assessments · {day.skipped} skips</p>
        {day.recommendations.slice(0,5).map(job=><p key={job.job_id}><Link className="text-link" to={'/jobs/'+job.job_id}>{job.title} · {job.company}</Link> · {job.overall_score}/100</p>)}
        {day.limitations.map(text=><p className="muted" key={text}>{text}</p>)}
      </article>)}
      {history.isPending?<Loading/>:!history.data?.length?<Empty title="No automation runs yet"/>:history.data.map(item=><article className="subcard" key={item.id}>
        <div className="actions"><Button kind="ghost" onClick={()=>setSelected(item.id)}>#{item.id} {label(item.kind)}</Button><Badge value={item.status}/><span>{dateText(item.started_at,true)}</span></div>
        {['failed','partial','degraded','interrupted'].includes(item.status)&&<Button disabled={active} onClick={()=>run.mutate(item.id)}>Retry run</Button>}
      </article>)}
      {current&&<article className="subcard"><h3>Run #{current.id}</h3><pre className="description">{JSON.stringify(current.result,null,2)}</pre>
        {current.status!=='running'&&<a className="btn secondary" href={'/api/automation/digests/'+current.id+'/export'} download>Download report</a>}</article>}
    </div></Panel></div>
  </>
}

export function NotificationsPage(){
  const client=useQueryClient()
  const inbox=useInbox()
  const update=useMutation({mutationFn:({id,dismiss}:{id?:number;dismiss?:boolean})=>api(id?'/notifications/'+id:'/notifications/read-all',json(id?'PATCH':'POST',id?{read:true,dismissed:dismiss}:undefined)),
    onSuccess:()=>void client.invalidateQueries({queryKey:inboxKey})})
  return <><PageHeader title="Notification Center" description={inbox.data?inbox.data.unread+' unread local notifications':undefined}
    actions={<><Link className="btn secondary" to="/automation">Notification preferences</Link><Button disabled={!inbox.data?.unread||update.isPending} onClick={()=>update.mutate({})}>Mark all as read</Button></>}/>
    <ErrorNotice error={inbox.error||update.error}/>
    {inbox.isPending?<Loading/>:!inbox.data?.items.length?<Empty title="No notifications"/>:inbox.data.items.map(item=><Panel key={item.id} className="mt-3" title={item.title}>
      <div className="panel-body"><Badge value={item.read_at?'Read':'Unread'}/><Badge value={item.kind}/><p>{item.message}</p>
        <div className="actions">{item.target&&/^\/(jobs|tracker)\/\d+$/.test(item.target)&&<Link className="btn secondary" to={item.target}>Open related record</Link>}
          {!item.read_at&&<Button disabled={update.isPending} onClick={()=>update.mutate({id:item.id})}>Mark as read</Button>}
          <Button disabled={update.isPending} onClick={()=>update.mutate({id:item.id,dismiss:true})}>Dismiss</Button>
        </div>
      </div></Panel>)}
  </>
}
