import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { App } from './app'
import { safeUrl, type Overview, type Resume, type SearchConfig, type SearchRun } from './api'

vi.mock('recharts',()=>({ResponsiveContainer:()=>null, PieChart:()=>null, Pie:()=>null, Cell:()=>null, Tooltip:()=>null}))
const config:SearchConfig={roles:['Python Developer'],cities:['Chennai'],remote_india:false,work_modes:null,employment_types:['full_time'],seniority:['junior'],posted_within_days:3,page_size:4,max_pages:1,detail_concurrency:2,detail_refresh_hours:72}
const time='2026-11-29T12:00:00Z'
const run:SearchRun={id:15,status:'completed',started_at:time,completed_at:time,duration_seconds:4.1,integration_source:'freehire_mcp',configuration:config,total_reported:8,total_is_lower_bound:true,retrieved:4,inserted:2,updated:2,duplicates:2,failed:0,request_failures:0,ignored_params:[],error_summary:null,capped:true,vacancies_verified:4,queries:[]}
const job={id:20,title:'Fixture Python Developer',company:'Imaginary Company',original_location:'Chennai',work_mode:'onsite',employment_type:'full_time',posted_at:time,discovered_at:time,vacancy_status:'open',catalog_source:'fixture',description:'<script>bad()</script>\nLocal job description',application_url:'javascript:bad()',mandatory_requirements:['Python'],preferred_requirements:[]}
const match={id:3,job_id:20,title:job.title,company:job.company,eligibility:'NEEDS_REVIEW',disposition:'REVIEW',overall_score:62,preference_suitability:'ALIGNED',evaluated_at:time,recommended_resume_id:2,stale:false,location:'Chennai',vacancy_status:'open',reality:'fresh'}
const requirement={kind:'skills',snippet:'Python or equivalent experience',source:'description',priority:'mandatory',confidence:'medium',ambiguity:null,outcome:'UNKNOWN',explanation:'Missing confirmed evidence',details:{evidence:'Unverified skill mention'}}
const assessment={requirements:[requirement],hard_failures:[],uncertain_requirements:['Missing confirmed evidence'],preference_suitability:{status:'ALIGNED',mismatches:[],uncertain:[],notes:[]},vacancy:{warnings:[]},score:{score:62,band:'Moderate',components:{skills:{score:50,contribution:17.5,reason:'Fixture'}}},recommended_resume:null,alternative_resume_score:null,resume_assessments:[],skill_evidence:{matched:['SQL'],missing_groups:[['Python']],related:{}},relevant_projects:[]}
const resume:Resume={id:2,name:'Fixture resume',resume_type:'AI_ML',version_label:'v1',target_roles:[],active:true,page_count:1,parse_status:'pending',parse_warnings:[],uploaded_at:time,parsed_at:null}
const profile={profile:{personal:{name:'Alex Example',email:null},education:[],experience:[],skills:[],projects:[],certifications:[],hackathons:[],achievements:[]},field_provenance:{},updated_at:time}
const overview:Overview={catalog:{jobs:14,vacancy_status:{open:11}},matching:{jobs:14,assessed_jobs:10,stale:0,eligibility:{ELIGIBLE:0,NEEDS_REVIEW:4,INELIGIBLE:6},disposition:{PRIORITIZE:0,REVIEW:3,SKIP:7}},recommended:0,preference_skips:1,new_jobs:3,active_resumes:2,profile:{completed:3,total:8,missing:['Graduation status']},recent_jobs:[],recent_matches:[],recent_runs:[run],last_success:run}
const page=<T,>(items:T[],total=items.length)=>({items,total,limit:12,offset:0})
function response(data:unknown,status=200){return new Response(JSON.stringify(data),{status,headers:{'Content-Type':'application/json'}})}
function fixture(path:string) {
  const url=new URL(path,'http://fixture')
  switch(url.pathname){
    case '/api/integrations/freehire/status': return response({status:'connected',detail:'Connected',tool_count:35})
    case '/api/dashboard/overview':return response(overview)
    case '/api/automation/status':return response({active:false,mode:'off',next:null,latest:[],last_success:[],failed:[]})
    case '/api/notifications':return response({items:[],unread:0})
    case '/api/applications/stats':return response({timezone:'Asia/Kolkata',submitted:0,preparing:0,active:0,assessments_pending:0,interviews_scheduled:0,offers:0,rejections:0,upcoming_deadlines:0,overdue_followups:0})
    case '/api/dashboard/settings':return response({search:config,weights:{skills:35,projects:25,experience:20,role:15,preferred:5},rest_fallback:false})
    case '/api/dashboard/jobs':return response(page([{...job,...(url.searchParams.get('offset')==='12'?{title:'Second-page job'}:{})}],14))
    case '/api/jobs/20':return response(job)
    case '/api/jobs/20/match':return response({...match,assessment})
    case '/api/search-runs':return response(page([run]))
    case '/api/resumes':return response(page([resume]))
    case '/api/profile':return response(profile)
    case '/api/profile/conflicts':
    case '/api/dashboard/profile-evidence':return response({items:[]})
    case '/api/dashboard/decisions':return response(url.searchParams.get('mode')==='review' ? page([{...match,employment_type:'full_time',posted_at:time,application_url:null,reasons:['skills'],assessment:{...assessment,matched_skills:[]}}]):page([]))
    default:return response({detail:'Unknown fixture route'},404)
  }
}
function renderAt(path:string, override?:(path:string,init?:RequestInit)=>Response|Promise<Response>|undefined){
  const fetcher=vi.fn(async (input:string,init?:RequestInit)=>await override?.(input,init) || fixture(input))
  vi.stubGlobal('fetch',fetcher)
  const query=new QueryClient({defaultOptions:{queries:{retry:false,refetchOnWindowFocus:false},mutations:{retry:false}}})
  render(<QueryClientProvider client={query}><MemoryRouter initialEntries={[path]}><App/></MemoryRouter></QueryClientProvider>)
  return fetcher
}
beforeEach(()=>{
  localStorage.clear()
  HTMLDialogElement.prototype.showModal=function(){this.setAttribute('open','')}
  HTMLDialogElement.prototype.close=function(){this.removeAttribute('open')}
})
afterEach(()=>{cleanup();vi.unstubAllGlobals()})
describe('Discovery Agents',()=>{
  it('runs each provider or both on demand and clears temporary content',async()=>{
    const temporary = {provider:'hiringant',provider_id:'fixture',title:'Temporary Engineer',company:'Fixture',location:'Chennai',
      source_url:'https://example.test/job',application_url:null,vacancy_status:'unknown',possible_duplicates:[]}
    const mock=renderAt('/discovery',(path,init)=>{
      if(path==='/api/discovery/agents')return response([
        {provider:'freehire',name:'Freehire',availability:'reachable',authentication:'existing_credentials',manual_search:true},
        {provider:'hiringant',name:'HiringAnt',availability:'unchecked',authentication:'public',manual_search:true,
          restriction:'Temporary results only. Persistent ingestion and scheduling are unavailable because provider permissions are unverified.'},
      ])
      if(path==='/api/discovery/search'){
        const selected=JSON.parse(String(init?.body)).provider
        const failed={provider:'freehire',status:'failed',count:0,duration_seconds:0.2,reported_total:null,has_more:null,
          error:{code:'timeout',retry_after:null},jobs:[]}
        const ok={provider:'hiringant',status:'succeeded',count:1,duration_seconds:0.1,reported_total:1,has_more:false,error:null,jobs:[temporary]}
        return response({agents:selected==='both'?[failed,ok]:selected==='freehire'?[failed]:[ok]})
      }
      if(path==='/api/discovery/details')return response({job:temporary,description:'<script>Fixture</script>',assessment:{...assessment,eligibility:'NEEDS_REVIEW'}})
    })
    const both=await screen.findByRole('button',{name:'Run both'})
    expect(await screen.findByText(/Persistent ingestion and scheduling are unavailable/)).toBeTruthy()
    expect(screen.getByText(/No sign-in/)).toBeTruthy()
    expect(mock.mock.calls.some(([path])=>path==='/api/discovery/search')).toBe(false)
    fireEvent.click(screen.getByRole('button',{name:'Run Freehire'}))
    expect(await screen.findByText('Timeout')).toBeTruthy()
    await waitFor(()=>expect((both as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(screen.getByRole('button',{name:'Run HiringAnt'}))
    expect(await screen.findByText('Temporary Engineer')).toBeTruthy()
    await waitFor(()=>expect((both as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(both)
    expect(await screen.findByText('Timeout')).toBeTruthy()
    expect(screen.getByText('Temporary Engineer')).toBeTruthy()
    const details=screen.getByRole('button',{name:'Details and local match'}) as HTMLButtonElement
    await waitFor(()=>expect(details.disabled).toBe(false))
    fireEvent.click(details)
    const dialog=await screen.findByRole('dialog')
    expect(within(dialog).getByText('<script>Fixture</script>')).toBeTruthy()
    expect(dialog.querySelector('script')).toBeNull()
    fireEvent.click(within(dialog).getByRole('button',{name:'Close dialog'}))
    fireEvent.click(screen.getByRole('button',{name:'Clear results'}))
    expect(screen.queryByText('Temporary Engineer')).toBeNull()
    const searches=mock.mock.calls.filter(([path])=>path==='/api/discovery/search')
    expect(searches.map(([,init])=>JSON.parse(String(init?.body)).provider)).toEqual(['freehire','hiringant','both'])
    expect(searches.every(([,init])=>init?.cache==='no-store')).toBe(true)
    expect(JSON.stringify([...Object.values(localStorage), ...Object.values(sessionStorage)])).not.toContain('Temporary Engineer')
  })

  it('aborts discovery on navigation and does not render a late result',async()=>{
    let signal:AbortSignal|null|undefined
    let finish:(value:Response)=>void=()=>undefined
    const late = new Promise<Response>(resolve=>{finish=resolve})
    const agent = {provider:'hiringant',name:'HiringAnt',availability:'unchecked',authentication:'public',manual_search:true}
    renderAt('/discovery',(path,init)=>{
      if(path==='/api/discovery/agents') return response([agent])
      if(path==='/api/discovery/search'){signal=init?.signal;return late}
    })
    fireEvent.click(await screen.findByRole('button',{name:'Run HiringAnt'}))
    await waitFor(()=>expect(signal?.aborted).toBe(false))
    fireEvent.click(screen.getByRole('link',{name:'Search History'}))
    await waitFor(()=>expect(signal?.aborted).toBe(true))
    fireEvent.click(screen.getByRole('link',{name:'Discovery Agents'}))
    await screen.findByRole('button',{name:'Run HiringAnt'})
    finish(response({agents:[{provider:'hiringant',status:'succeeded',count:1,duration_seconds:0.1,reported_total:1,
      error:null,jobs:[{provider:'hiringant',provider_id:'late',title:'SyntheticLateDiscoverySentinel',possible_duplicates:[]}]}]}))
    await late
    expect(screen.queryByText('SyntheticLateDiscoverySentinel')).toBeNull()
    expect(JSON.stringify([...Object.values(localStorage), ...Object.values(sessionStorage)])).not.toContain('SyntheticLateDiscoverySentinel')
  })
})
describe('JobPilot dashboard',()=>{
  it('renders backend-derived catalog and eligibility statistics',async()=>{
    renderAt('/')
    expect(await screen.findByText('14')).toBeTruthy()
    expect(screen.getByText('11')).toBeTruthy()
    expect(screen.getByText('Graduation status')).toBeTruthy()
  })
  it('explains an empty recommendation list',async()=>{
    renderAt('/recommendations')
    expect(await screen.findByText('No current recommendations')).toBeTruthy()
    expect(await screen.findByText(/10 evaluated.*3 waiting for review.*7 skipped/)).toBeTruthy()
  })
  it('debounces title filters and paginates on the server',async()=>{
    const mock=renderAt('/jobs')
    expect(await screen.findByRole('link',{name:job.title})).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Role / job title'),{target:{value:'Python'}})
    await waitFor(()=>expect(mock.mock.calls.some(([url])=>url.includes('title=Python'))).toBe(true))
    fireEvent.click(screen.getByRole('button',{name:'Next'}))
    expect(await screen.findByRole('link',{name:'Second-page job'})).toBeTruthy()
    expect(mock.mock.calls.some(([url])=>url.includes('offset=12'))).toBe(true)
  })
  it('displays an actual job assessment and keeps HTML and unsafe URLs inert',async()=>{
    renderAt('/jobs/20')
    expect(await screen.findByRole('heading',{name:job.title})).toBeTruthy()
    expect(await screen.findByText('Uncertain requirements')).toBeTruthy()
    expect(screen.getByText(/<script>bad/)).toBeTruthy()
    expect(document.querySelector('script')).toBeNull()
    expect(screen.queryByRole('link',{name:/Open application/})).toBeNull()
    expect(safeUrl('data:text/html,anything')).toBeUndefined()
  })
  it('exposes review evidence and sends the selected reason to the backend',async()=>{
    const mock=renderAt('/review')
    expect(await screen.findByText('Requirement evidence and candidate values')).toBeTruthy()
    expect(screen.getByText('Missing confirmed evidence',{selector:'li'})).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Review reason'),{target:{value:'skills'}})
    await waitFor(()=>expect(mock.mock.calls.some(([url])=>url.includes('reason=skills'))).toBe(true))
  })
  it('uploads the PDF bytes and existing metadata contract',async()=>{
    const mock=renderAt('/resumes',(path,init)=>path==='/api/resumes/upload'&&init?.method==='POST'?response(resume,201):undefined)
    expect(await screen.findByText(resume.name)).toBeTruthy()
    fireEvent.click(screen.getByRole('button',{name:'Upload PDF'}))
    const dialog=screen.getByRole('dialog')
    const file=new File(['%PDF-1.7'],'private-fixture.pdf',{type:'application/pdf'})
    fireEvent.change(within(dialog).getByLabelText('PDF file'),{target:{files:[file]}})
    fireEvent.submit(dialog.querySelector('form')!)
    await waitFor(()=>expect(mock.mock.calls.some(([path,init])=>path==='/api/resumes/upload'&&init?.body===file)).toBe(true))
  })
  it('saves only edited personal profile fields',async()=>{
    const mock=renderAt('/profile',(url,init)=>url==='/api/profile'&&init?.method==='PATCH'?response({...profile,profile:{...profile.profile,personal:{name:'Edited',email:null}}}):undefined)
    const name=await screen.findByLabelText('Candidate name')
    fireEvent.change(name,{target:{value:'Edited'}})
    fireEvent.click(screen.getByRole('button',{name:'Save profile section'}))
    await waitFor(()=>{
      const patch=mock.mock.calls.find(([,init])=>init?.method==='PATCH')
      expect(JSON.parse(String(patch?.[1]?.body))).toEqual({personal:{name:'Edited'},confirm_evidence_ids:[]})
    })
  })
  it('starts a search and polls the persisted run every two seconds',async()=>{
    let polls=0
    const mock=renderAt('/jobs?find=1',(path,init)=>{
      if(path==='/api/jobs/ingest'&&init?.method==='POST') return response({run_id:15,status:'queued',status_url:'/api/search-runs/15'},202)
      if(path==='/api/search-runs/15') return response({...run,status:++polls===1?'queued':'completed'})
    })
    const dialog=await screen.findByRole('dialog')
    fireEvent.click(await within(dialog).findByRole('button',{name:'Start search'}))
    expect(await screen.findByText(/Checking status every 2 seconds/)).toBeTruthy()
    await waitFor(()=>expect(polls).toBeGreaterThanOrEqual(2),{timeout:4500})
    expect(await screen.findByText(/configured page limit capped/)).toBeTruthy()
    expect(mock.mock.calls.filter(([path])=>path==='/api/jobs/ingest')).toHaveLength(1)
  },10000)
  it('renders a useful message when the local backend is unavailable',async()=>{
    renderAt('/',(path)=>path==='/api/dashboard/overview'?Promise.reject(new Error('offline')):undefined)
    expect(await screen.findByRole('alert')).toHaveProperty('textContent',expect.stringContaining('local backend could not be reached'))
    expect(screen.getByRole('button',{name:'Retry'})).toBeTruthy()
  })
  it('persists only the selected theme',()=>{
    renderAt('/')
    fireEvent.click(screen.getByRole('button',{name:'Switch to dark theme'}))
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(localStorage.getItem('jobpilot-theme')).toBe('dark')
    expect(localStorage.length).toBe(1)
  })
})


describe('Application Assistant',()=>{
  const draft={draft_id:4,version:1,text:'I have worked with Python.',generated_text:'I have worked with Python.',provider:'deterministic-local-v1',status:'draft',stale:false,warnings:[],settings:{material:'email',resume_id:2,question:null,character_limit:80,word_limit:20,tone:'natural'},evidence:[{claim:'I have worked with Python.',field:'skills.0.original_name',source:'confirmed_profile',resume_evidence_ids:[4]}]}
  it('generates, edits, copies and saves a locally versioned draft',async()=>{
    const clipboard=vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:clipboard}})
    let saved:typeof draft|null=null
    const fetcher=renderAt('/applications?job=20',(path,init)=>{
      if(path.startsWith('/api/application-drafts?'))return response(page(saved?[saved]:[]))
      if(path.includes('/versions?'))return response(page([saved||draft]))
      if(path.endsWith('/generate'))return response(draft,201)
      if(path==='/api/application-drafts/4'&&init?.method==='PATCH'){
        saved={...draft,...JSON.parse(String(init.body)),version:2}
        return response(saved)
      }
      if(path.endsWith('/application-readiness'))return response({title:job.title,company:job.company,vacancy:{status:'open',warnings:[]},eligibility:'INELIGIBLE',assessment_stale:false,preference_suitability:'ALIGNED',score:52,hard_failures:['Degree requirement failed'],recommended_resume_id:2,application_url:null,application_requirements:[],known_questions:[],missing_profile:['Work authorization'],draft_count:saved?1:0,ready_count:0})
      if(path.startsWith('/api/jobs/20/resume-suggestions'))return response({documented_skills:[],missing_evidence:[],supported_keywords:[],projects:[],suggestions:[],requirements:[]})
      return undefined
    })
    expect(await screen.findByText('Degree requirement failed')).toBeTruthy()
    fireEvent.click(screen.getByRole('button',{name:'Generate draft'}))
    const input=await screen.findByLabelText('Draft text')
    await waitFor(()=>expect((input as HTMLTextAreaElement).readOnly).toBe(false))
    fireEvent.change(input,{target:{value:'My reviewed text.'}})
    expect(screen.getByText(/17 \/ 80 characters/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button',{name:'Copy'}))
    await waitFor(()=>expect(clipboard).toHaveBeenCalledWith('My reviewed text.'))
    fireEvent.click(screen.getByRole('button',{name:'Save draft'}))
    expect(await screen.findByText('Draft version saved locally.')).toBeTruthy()
    expect(fetcher.mock.calls.some(([path,init])=>path==='/api/application-drafts/4'&&init?.method==='PATCH')).toBe(true)
  })
  it('renders a pending and failed generation request',async()=>{
    let finish:(response:Response)=>void=()=>undefined
    const pending=new Promise<Response>(resolve=>{finish=resolve})
    renderAt('/applications?job=20',(path)=>path.endsWith('/generate')?pending:path.startsWith('/api/application-drafts?')?response(page([])):undefined)
    const generate=await screen.findByRole('button',{name:'Generate draft'})
    await waitFor(()=>expect((generate as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(generate)
    expect(await screen.findByRole('button',{name:'Generating…'})).toBeTruthy()
    finish(response({detail:{code:'active_resume_required'}},422))
    expect(await screen.findByText('active resume required')).toBeTruthy()
  })
})
describe('Application Tracker',()=>{
  it('shows a useful empty pipeline and sends a manual application form',async()=>{
    const requests=renderAt('/tracker',(path,init)=>{
      const url=new URL(path,'http://fixture')
      if(url.pathname==='/api/applications'&&init?.method==='POST')return response({detail:{code:'possible_duplicate_application'}},409)
      if(url.pathname==='/api/applications'||url.pathname==='/api/applications/tasks')return response(page([]))
      return undefined
    })
    expect(await screen.findByText('No applications found')).toBeTruthy()
    fireEvent.click(screen.getByRole('button',{name:'New application'}))
    const dialog=screen.getByRole('dialog')
    fireEvent.change(within(dialog).getByLabelText('Company',{exact:true}),{target:{value:'Fixture Company'}})
    fireEvent.change(within(dialog).getByLabelText('Job title'),{target:{value:'Backend Engineer'}})
    fireEvent.change(within(dialog).getByLabelText('Source',{exact:true}),{target:{value:'Referral'}})
    fireEvent.submit(dialog.querySelector('form')!)
    expect(await screen.findByText('possible duplicate application')).toBeTruthy()
    const request=requests.mock.calls.find(([,init])=>init?.method==='POST')
    expect(JSON.parse(String(request?.[1]?.body))).toMatchObject({company:'Fixture Company',title:'Backend Engineer',source:'Referral',status:'SHORTLISTED'})
  })
  it('opens keyboard-accessible board transitions and records explicit confirmation',async()=>{
    const item={id:1,title:'Fictional Engineer',company:'Fixture Company',source:'Referral',application_date:null,status:'PREPARING',allowed_statuses:['APPLIED'],revision:3,priority:'normal'}
    const requests=renderAt('/tracker',(path,init)=>{
      const url=new URL(path,'http://fixture')
      if(url.pathname==='/api/applications')return response(page([item]))
      if(url.pathname==='/api/applications/tasks')return response(page([]))
      if(url.pathname==='/api/applications/1/transition'&&init?.method==='POST')return response({...item,status:'APPLIED'})
      return undefined
    })
    fireEvent.change(await screen.findByLabelText('Move Fictional Engineer'),{target:{value:'APPLIED'}})
    const dialog=screen.getByRole('dialog')
    fireEvent.change(within(dialog).getByLabelText('Submission date'),{target:{value:'2025-01-02'}})
    fireEvent.click(within(dialog).getByText('I confirm the recorded submission actually happened.'))
    fireEvent.submit(dialog.querySelector('form')!)
    await waitFor(()=>expect(screen.queryByRole('dialog')).toBeNull())
    const request=requests.mock.calls.find(([,init])=>init?.method==='POST')
    expect(JSON.parse(String(request?.[1]?.body))).toMatchObject({status:'APPLIED',revision:3,application_date:'2025-01-02',confirm_submission:true})
  })
})
describe('Recruiter Discovery',()=>{
  it('renders manual search links separately from contact results',async()=>{
    renderAt('/research?job=20',path=>path==='/api/research/jobs/20/contacts'?response({
      company:'Imaginary Company',company_id:1,title:'Fixture role',application_url:null,instructions:[],
      suggestions:[{url:'https://www.google.com/search?q=Fixture',query:'Fixture recruiting'}],contacts:[],research:[],
    }):path.startsWith('/api/jobs?')?response(page([job])):undefined)
    expect(await screen.findByRole('link',{name:'Fixture recruiting'})).toBeTruthy()
    expect(screen.getByText('No contacts recorded')).toBeTruthy()
  })
  it('shows a useful research request error',async()=>{
    renderAt('/research?job=20',path=>path==='/api/research/jobs/20/contacts'?
      response({detail:{code:'catalog_employer_required'}},404):path.startsWith('/api/jobs?')?response(page([job])):undefined)
    expect(await screen.findByText('catalog employer required')).toBeTruthy()
  })
})
describe('Automation',()=>{
  it('edits and saves a disabled preset',async()=>{
    const preset={name:'Morning jobs',kind:'discovery',timezone:'Asia/Kolkata',times:['08:00'],weekdays:[0],catch_up:true,enabled:false}
    const requests=renderAt('/automation',(path,init)=>{
      if(path==='/api/automation/schedules')return response(init?.method==='POST'?{id:1,definition:preset}:{items:[],presets:[preset]})
      if(path==='/api/automation/runs')return response([])
      return undefined
    })
    await screen.findByRole('option',{name:'Morning jobs'})
    fireEvent.change(await screen.findByLabelText('Add schedule preset'),{target:{value:'discovery'}})
    const input=await screen.findByLabelText('Times (HH:MM, comma-separated)')
    fireEvent.change(input,{target:{value:'08:00, 13:00'}})
    fireEvent.submit(input.closest('form')!)
    await waitFor(()=>expect(requests.mock.calls.some(([path,init])=>path==='/api/automation/schedules'&&init?.method==='POST'&&JSON.parse(String(init.body)).times.length===2)).toBe(true))
  })
  it('renders unread notifications and marks them read explicitly',async()=>{
    let unread=1
    renderAt('/notifications',(path,init)=>{
      if(path==='/api/notifications/read-all'&&init?.method==='POST'){unread=0;return response({updated:1})}
      if(path==='/api/notifications')return response({unread,items:[{id:1,title:'Fixture due',message:'Fictional deadline',kind:'deadline',target:'/tracker/1',read_at:unread?null:'2026-11-30'}]})
      return undefined
    })
    expect(await screen.findByText('1 unread local notifications')).toBeTruthy()
    fireEvent.click(screen.getByRole('button',{name:'Mark all as read'}))
    expect(await screen.findByText('0 unread local notifications')).toBeTruthy()
  })
})
describe('Job Sources',()=>{
  it('previews a CSV upload, imports to watchlist, discovers jobs and saves to Tracker',async()=>{
    let watchlistItems:{id:number;company_name:string;company_type:string|null;locations:string[];notes:string|null;careers_url:string|null;direct_job_url:string|null;ats_provider:string|null;ats_board_token:string|null;active:boolean;last_checked_at:string|null}[]=[]
    const requests=renderAt('/sources',(path,init)=>{
      if(path==='/api/sources/watchlist')return response(watchlistItems)
      if(path==='/api/sources/history')return response([])
      if(path==='/api/sources/preview'&&init?.method==='POST'){
        return response({
          filename:'companies.csv',file_hash:'abc1234567890def',format:'csv',sheets_scanned:['csv'],errors:[],warnings:[],
          rows:[{row_index:1,company_name:'Acme AI',company_type:'Product',locations:['Bengaluru'],notes:null,careers_url:'https://boards.greenhouse.io/acmeai',direct_job_url:null,ats_provider:'greenhouse',ats_board_token:'acmeai',recruiter_info:{},confidence:'high',duplicate:false,existing_watchlist_id:null,excluded:false,errors:[],warnings:[],provenance:{sheet:'csv',source_row:2}}],
        })
      }
      if(path==='/api/sources/import'&&init?.method==='POST'){
        watchlistItems=[{id:1,company_name:'Acme AI',company_type:'Product',locations:['Bengaluru'],notes:null,careers_url:'https://boards.greenhouse.io/acmeai',direct_job_url:null,ats_provider:'greenhouse',ats_board_token:'acmeai',active:true,last_checked_at:null}]
        return response({import_id:1,inserted:1,updated:0,total:1})
      }
      if(path==='/api/sources/discover'&&init?.method==='POST'){
        return response({id:10,status:'completed',progress:{total:1,completed:1,failed:0,current_company:null},results:{vacancies:[{id:'v1',watchlist_id:1,company_name:'Acme AI',title:'Python Engineer',location:'Bengaluru',description:'Freshers welcome',application_url:'https://boards.greenhouse.io/acmeai/jobs/1',source_url:'https://boards.greenhouse.io/acmeai/jobs/1',source_kind:'greenhouse',vacancy_status:'verified_active',evidence:['Greenhouse'],eligibility:'ELIGIBLE',disposition:'PRIORITIZE',score:90,band:'Excellent',duplicate_of_job_id:null,already_tracked:false}],company_statuses:[]},error_summary:null})
      }
      if(path==='/api/sources/discover/10'){
        return response({id:10,status:'completed',progress:{total:1,completed:1,failed:0,current_company:null},results:{vacancies:[{id:'v1',watchlist_id:1,company_name:'Acme AI',title:'Python Engineer',location:'Bengaluru',description:'Freshers welcome',application_url:'https://boards.greenhouse.io/acmeai/jobs/1',source_url:'https://boards.greenhouse.io/acmeai/jobs/1',source_kind:'greenhouse',vacancy_status:'verified_active',evidence:['Greenhouse'],eligibility:'ELIGIBLE',disposition:'PRIORITIZE',score:90,band:'Excellent',duplicate_of_job_id:null,already_tracked:false}],company_statuses:[]},error_summary:null})
      }
      if(path==='/api/sources/track'&&init?.method==='POST')return response({job_id:42,application:{id:99,status:'SHORTLISTED'}})
      return undefined
    })
    await screen.findByText('Smart Job Source Importer')
    const fileInput=document.querySelector('input[type="file"]') as HTMLInputElement
    const file=new File(['Company,Careers URL\nAcme AI,https://boards.greenhouse.io/acmeai\n'],'companies.csv',{type:'text/csv'})
    fireEvent.change(fileInput,{target:{files:[file]}})
    expect(await screen.findByText(/Preview: companies\.csv/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button',{name:/Import Selected/}))
    expect(await screen.findByText('Acme AI')).toBeTruthy()
    fireEvent.click(screen.getByRole('button',{name:/Discover Active Jobs/}))
    expect(await screen.findByText('Python Engineer')).toBeTruthy()
    fireEvent.click(screen.getByRole('button',{name:/Save to Tracker/}))
    await waitFor(()=>expect(requests.mock.calls.some(([path,init])=>path==='/api/sources/track'&&init?.method==='POST')).toBe(true))
  })
})
