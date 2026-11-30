import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { ArrowDownRight, ArrowRight, ArrowUpRight, BriefcaseBusiness, CircleCheck, ClipboardList, Clock3, FileText, Plus, Radar, Sparkles, UserRoundCheck } from 'lucide-react'
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from 'recharts'
import { api, type Overview } from './api'
import { Badge, dateText, Empty, ErrorNotice, Loading, PageHeader, Panel } from './ui'

import { trackerStats, type Statistics } from './tracker-shared'

import { AutomationSummary } from './automation'

export function OverviewPage() {
  const query=useQuery({queryKey:['overview'],queryFn:({signal})=>api<Overview>('/dashboard/overview',{signal})})
  const data=query.data
  return <>
    <div className="eyeline"><span className="dot purple"/> WORKSPACE OVERVIEW</div>
    <PageHeader title="Overview" description="Track discoveries, review eligibility, and focus on the right opportunities." actions={<Link className="btn primary" to="/jobs?find=1"><Plus size={18}/> Find Jobs</Link>}/>
    {query.isPending?<Loading text="Loading your workspace…"/>:query.isError?<ErrorNotice error={query.error} retry={()=>void query.refetch()}/>:data&&<Dashboard data={data}/>}
    <PipelineSummary/>{!query.isError&&<AutomationSummary/>}
  </>
}

function Dashboard({data}:{data:Overview}) {
  const {catalog, matching, recent_jobs, recent_runs, profile}=data
  const chart=[
    {name:'Eligible', value:matching.eligibility.ELIGIBLE,color:'#27aa7c'},
    {name:'Needs review', value:matching.eligibility.NEEDS_REVIEW,color:'#e9a23a'},
    {name:'Ineligible', value:matching.eligibility.INELIGIBLE,color:'#cf6571'},
  ]
  const assessed=chart.reduce((sum,row)=>sum+row.value,0)
  const metrics=[
    {name:'Total jobs',value:catalog.jobs,foot:data.new_jobs+' discovered in the last 24h',icon:BriefcaseBusiness,style:'indigo',link:'/jobs'},
    {name:'Open vacancies',value:catalog.vacancy_status.open??0,foot:'Currently marked open',icon:CircleCheck,style:'green',link:'/jobs?vacancy_status=open'},
    {name:'Recommended',value:data.recommended,foot:'Eligible and preference-aligned',icon:Sparkles,style:'indigo',link:'/recommendations'},
    {name:'Manual review',value:matching.disposition.REVIEW??0,foot:'Opportunities to verify',icon:ClipboardList,style:'amber',link:'/review'},
  ]
  return <>
    <div className="metrics">{metrics.map(({name,value,foot,icon:Icon,style,link})=><Link key={name} to={link} className="metric panel"><div className="metric-top"><span className={'icon-box '+style}><Icon size={19}/></span><ArrowUpRight size={16} className="muted"/></div><span className="metric-name">{name}</span><strong>{value}</strong><span className="metric-foot">{foot}</span></Link>)}</div>
    <div className="dashboard-grid">
      <Panel title="Recent discoveries" aside={<Link className="text-link" to="/jobs">View all jobs <ArrowRight size={14}/></Link>}>
        {recent_jobs.length?<div className="table-wrap"><table className="table discoveries"><thead><tr><th>Job / Company</th><th>Location</th><th>Vacancy</th><th>Discovered</th></tr></thead><tbody>{recent_jobs.map(job=><tr key={job.id}><td><Link className="row-link" to={'/jobs/'+job.id}>{job.title}</Link><small>{job.company}</small></td><td>{job.original_location||'—'}</td><td><Badge value={job.vacancy_status||'Unknown'}/></td><td>{dateText(job.discovered_at)}</td></tr>)}</tbody></table></div>:<Empty title="No jobs discovered"><Link to="/jobs?find=1">Find your first jobs</Link></Empty>}
      </Panel>
      <Panel title="Eligibility distribution" aside={<span className="tiny">Current assessments</span>} className="eligibility-panel">
        {assessed?<div className="donut" role="img" aria-label={'Eligibility distribution: '+chart.map(row=>row.name+' '+row.value).join(', ')}>
          <ResponsiveContainer width="100%" height="100%" initialDimension={{width:240,height:190}}><PieChart><Pie data={chart} dataKey="value" nameKey="name" cx="50%" cy="50%" innerRadius={56} outerRadius={76} stroke="none" paddingAngle={2} isAnimationActive={false}>{chart.map(row=><Cell key={row.name} fill={row.color}/>)}</Pie><Tooltip/></PieChart></ResponsiveContainer><div className="donut-center"><b>{assessed}</b><small>assessed</small></div>
        </div>:<Empty title="No current assessments">Evaluate your stored jobs to see a distribution.</Empty>}
        <div className="chart-legend">{chart.map(row=><div key={row.name}><i style={{background:row.color}}/>{row.name}<strong>{row.value}</strong></div>)}<div><i style={{background:'var(--muted)'}}/>Preference skips<strong>{data.preference_skips}</strong></div></div>
      </Panel>
      <Panel title="Latest assessments" aside={<Link to="/review" className="text-link">Review queue <ArrowRight size={14}/></Link>}>
        {data.recent_matches.length?<div className="activity-list">{data.recent_matches.map(match=><Link to={'/jobs/'+match.job_id} key={match.id} className="activity-row"><span className="icon-box small indigo"><Radar size={16}/></span><span className="activity-name"><strong>{match.title}</strong><small>{match.company}</small></span><Badge value={match.eligibility}/><span className="score">{match.overall_score??'—'}</span></Link>)}</div>:<Empty title="No assessments yet"><Link to="/jobs">Evaluate jobs from the explorer</Link></Empty>}
      </Panel>
      <Panel title="Candidate readiness" aside={<UserRoundCheck size={19} className="muted"/>}>
        <div className="profile-summary"><strong>{profile.completed}<span> / {profile.total}</span></strong><span>tracked fields present</span></div>
        <progress className="completion" aria-label="Candidate profile completeness" value={profile.completed} max={profile.total}/>
        <div className="missing-list">{profile.missing.slice(0,4).map(item=><span key={item}><i/>{item}</span>)}</div>
        <div className="panel-footer"><Link className="text-link" to="/profile">Review profile <ArrowRight size={14}/></Link><Link className="compact-link" to="/resumes"><FileText size={15}/> {data.active_resumes} active resumes</Link></div>
      </Panel>
      <Panel title="Recent search history" aside={<Link className="text-link" to="/history">Search history <ArrowRight size={14}/></Link>}>
        {recent_runs.length?<div className="activity-list">{recent_runs.map(run=><Link className="activity-row" key={run.id} to={'/history/'+run.id}><span className="icon-box small indigo"><Clock3 size={16}/></span><span className="activity-name"><strong>Search #{run.id}</strong><small>{dateText(run.started_at,true)}</small></span><Badge value={run.status}/><span>{run.retrieved} results</span></Link>)}</div>:<Empty title="No searches yet"/>}
      </Panel>
      <Panel title="Latest ingestion" aside={<ArrowDownRight className="muted" size={19}/>}>
        <div className="quick-facts"><div><span>Last successful search</span><strong>{dateText(data.last_success?.completed_at,true)}</strong></div><div><span>Latest duration</span><strong>{recent_runs[0]?.duration_seconds!=null?recent_runs[0].duration_seconds.toFixed(1)+' s':'—'}</strong></div><div><span>Latest source</span><strong>{recent_runs[0]?.integration_source==='freehire_mcp'?'Freehire MCP':recent_runs[0]?.integration_source||'—'}</strong></div></div>
      </Panel>
    </div>
  </>
}


function PipelineSummary(){
  const query=useQuery({queryKey:trackerStats,queryFn:()=>api<Statistics>('/applications/stats'),retry:false})
  const data=query.data
  const fields:[string,number][] = data ? [['Submitted',data.submitted],['Preparing',data.preparing],['Active processes',data.active],
    ['Assessments pending',data.assessments_pending],['Interviews scheduled',data.interviews_scheduled],['Offers received',data.offers],
    ['Rejections',data.rejections],['Upcoming deadlines',data.upcoming_deadlines],['Overdue follow-ups',data.overdue_followups]] : []
  return <Panel className="mt-3" title="Application pipeline" aside={<Link className="text-link" to="/tracker">Open Applications <ArrowRight size={15}/></Link>}>
    <div className="panel-body">{query.isPending?<Loading/>:query.error?<ErrorNotice error={query.error}/>:data&&<>
      {!data.submitted&&!data.preparing&&!data.active&&<Empty title="No submissions recorded">Track a catalog job or add an application from another source.</Empty>}
      <div className="quick-facts">{fields.map(([name,count])=><div key={name}><span>{name}</span><strong>{count}</strong></div>)}</div>
    </>}</div>
  </Panel>
}