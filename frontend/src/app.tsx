import { lazy, Suspense, useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { NavLink, Link, Outlet, Route, Routes, useLocation } from 'react-router-dom'
import { LayoutDashboard, BriefcaseBusiness, Sparkles, ClipboardCheck, CircleSlash2, FileText, UserRound, History, Settings2, Compass, PanelLeftClose, PanelLeftOpen, Moon, Sun, ChevronRight, Plus, Database, Menu, FilePenLine, FileSpreadsheet } from 'lucide-react'
import { api, type Connection } from './api'
import { Badge, Button, Empty, Loading } from './ui'
const OverviewPage = lazy(() => import('./overview').then(module=>({default:module.OverviewPage})))
const ResearchPage = lazy(() => import('./research').then(module=>({default:module.ResearchPage})))
const AutomationPage = lazy(() => import('./automation').then(module=>({default:module.AutomationPage})))
const NotificationsPage = lazy(() => import('./automation').then(module=>({default:module.NotificationsPage})))
const TrackerPage = lazy(() => import('./tracker').then(module=>({default:module.TrackerPage})))
const ApplicationPage = lazy(() => import('./applications').then(module=>({default:module.ApplicationPage})))
const DiscoveryPage = lazy(() => import('./discovery').then(module=>({default:module.DiscoveryPage})))
const SourcesPage = lazy(() => import('./sources').then(module=>({default:module.SourcesPage})))
import { Explorer, JobDetail } from './jobs'
import { Decisions } from './decisions'
import { ResumePage, ProfilePage } from './candidate'
import { HistoryPage, SettingsPage } from './settings'

const navigation=[
  {section:'WORKSPACE',items:[['/','Overview',LayoutDashboard],['/jobs','Job Explorer',BriefcaseBusiness],['/sources','Job Sources',FileSpreadsheet],['/recommendations','Recommendations',Sparkles],['/review','Manual Review',ClipboardCheck],['/skipped','Skipped Jobs',CircleSlash2],['/applications','Application Assistant',FilePenLine],['/tracker','Applications',ClipboardCheck],['/research','Recruiter Discovery',UserRound]]},
  {section:'CANDIDATE',items:[['/resumes','Resumes',FileText],['/profile','Candidate Profile',UserRound]]},
  {section:'OPERATIONS',items:[['/discovery','Discovery Agents',Compass],['/history','Search History',History],['/settings','Settings',Settings2],['/automation','Automation',Settings2],['/notifications','Notifications',ClipboardCheck]]},
] as const

export function useConnection() {
  return useQuery({queryKey:['connection'],queryFn:({signal})=>api<Connection>('/integrations/freehire/status',{signal}),staleTime:60_000})
}
function Shell() {
  const [collapsed,setCollapsed]=useState(false)
  const [mobile,setMobile]=useState(false)
  const [dark,setDark]=useState(()=>window.localStorage.getItem('jobpilot-theme')==='dark')
  useEffect(()=>{document.documentElement.dataset.theme=dark?'dark':'light';window.localStorage.setItem('jobpilot-theme',dark?'dark':'light')},[dark])
  const {pathname}=useLocation()
  const section=navigation.flatMap(group=>[...group.items]).find(([url])=>url==='/'?pathname===url:pathname===url||pathname.startsWith(url+'/'))
  const connection=useConnection()
  const themeButton=<Button kind="ghost" aria-label={dark?'Switch to light theme':'Switch to dark theme'} onClick={()=>setDark(!dark)}>{dark?<Sun size={19}/>:<Moon size={18}/>}</Button>
  return <div className={'shell '+(collapsed?'collapsed ':'')+(mobile?'mobile-open':'')}>
    <a className="skip" href="#main-content">Skip to content</a>
    {mobile&&<button className="overlay" aria-label="Close navigation" onClick={()=>setMobile(false)}/>}
    <aside className="sidebar" aria-label="Workspace navigation">
      <Link to="/" className="brand" onClick={()=>setMobile(false)}><span className="brand-mark"><Compass size={22}/></span><span className="brand-label"><b>JobPilot AI</b><small>Recruitment workspace</small></span></Link>
      <nav>{navigation.map(group=><div className="nav-group" key={group.section}><p>{group.section}</p>
        {group.items.map(([url,name,Icon])=><NavLink end={url==='/'} to={url} title={name} key={url} onClick={()=>setMobile(false)}>
          <Icon size={18}/><span>{name}</span></NavLink>)}</div>)}</nav>
      <div className="sidebar-footer"><span className="local-icon"><Database size={16}/></span><span className="brand-label"><b>Local workspace</b><small>Private on this device</small></span></div>
    </aside>
    <div className="workspace">
      <header className="topbar"><div className="breadcrumbs">
        <Button kind="ghost" className="desktop-toggle" aria-label={collapsed?'Expand sidebar':'Collapse sidebar'} onClick={()=>setCollapsed(!collapsed)}>{collapsed?<PanelLeftOpen size={18}/>:<PanelLeftClose size={18}/>}</Button>
        <Button kind="ghost" className="mobile-toggle" aria-label="Open navigation" onClick={()=>setMobile(!mobile)}><Menu size={20}/></Button>
        <span className="crumb-root">Workspace</span><ChevronRight size={13}/><strong>{section?.[1] || 'JobPilot'}</strong>
      </div><div className="actions"><Link className="top-connection" to="/settings"><span>Freehire</span><Badge value={connection.data?.status || (connection.isError?'Unavailable':'Checking')}/></Link>{themeButton}<Link className="btn primary top-find" to="/jobs?find=1"><Plus size={17}/> Find Jobs</Link></div></header>
      <main id="main-content"><Suspense fallback={<Loading/>}><Outlet context={{dark,setDark}}/></Suspense></main>
    </div>
  </div>
}
export function App() {
  return <Routes><Route element={<Shell/>}>
    <Route index element={<OverviewPage/>}/><Route path="jobs" element={<Explorer/>}/><Route path="jobs/:id" element={<JobDetail/>}/>
    <Route path="recommendations" element={<Decisions mode="recommendations"/>}/><Route path="review" element={<Decisions mode="review"/>}/>
    <Route path="skipped" element={<Decisions mode="skipped"/>}/><Route path="resumes" element={<ResumePage/>}/>
    <Route path="profile" element={<ProfilePage/>}/><Route path="history" element={<HistoryPage/>}/><Route path="history/:id" element={<HistoryPage/>}/>
    <Route path="discovery" element={<DiscoveryPage/>}/>
    <Route path="sources" element={<SourcesPage/>}/>
    <Route path="research" element={<ResearchPage/>}/><Route path="automation" element={<AutomationPage/>}/><Route path="notifications" element={<NotificationsPage/>}/><Route path="tracker" element={<TrackerPage/>}/><Route path="tracker/:id" element={<TrackerPage/>}/><Route path="applications" element={<ApplicationPage/>}/><Route path="settings" element={<SettingsPage/>}/><Route path="*" element={<Empty title="Page not found"><Link to="/">Go to Overview</Link></Empty>}/>
  </Route></Routes>
}

