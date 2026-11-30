export type RecordData = Record<string, unknown>
export type Page<T> = {items:T[]; total:number; limit:number; offset:number}
export type Eligibility = 'ELIGIBLE'|'INELIGIBLE'|'NEEDS_REVIEW'
export type Match = {id:number; job_id:number; eligibility:Eligibility; disposition:string; overall_score:number|null; preference_suitability:string; evaluated_at:string; recommended_resume_id:number|null; stale:boolean; title:string; company:string; location:string|null; vacancy_status:string; reality:string|null}
export type Job = {id:number; title:string; company:string; original_location:string|null; work_mode:string|null; employment_type:string|null; seniority:string|null; posted_at:string|null; discovered_at:string; vacancy_status:string|null; vacancy_verified_at:string|null; description?:string|null; summary:string|null; mandatory_requirements:string[]|null; preferred_requirements:string[]|null; salary_min:number|null; salary_max:number|null; salary_currency:string|null; salary_period:string|null; catalog_source:string|null; reality:string|null; ghost_level:string|null; fake_freshness:boolean|null; application_url:string|null; freehire_url:string|null; match?:Match}
export type Requirement = {kind:string; snippet:string; source:string; priority:string; confidence:string; ambiguity:string|null; outcome:string; explanation:string; details:RecordData}
export type ResumeRank = {id:number; name:string; score:number; explanation:string; missing_evidence:string[]; missing_skill_groups:string[][]}
export type Assessment = Match & {assessment:{requirements:Requirement[]; hard_failures:string[]; uncertain_requirements:string[]; preference_suitability:{status:string; mismatches:string[]; uncertain:string[]; notes:string[]}; vacancy:{warnings:string[]}; score:{score:number|null; band:string|null; components:Record<string,{score:number|null; contribution:number; reason:string}>}; recommended_resume:ResumeRank|null; alternative_resume_score:number|null; resume_assessments:ResumeRank[]; skill_evidence:{matched:string[]; missing_groups:string[][]; related:Record<string,string[]>}; relevant_projects:{name:string|null; matched_topics:string[]}[]}}
export type Resume = {id:number; name:string; resume_type:string; version_label:string|null; target_roles:string[]; active:boolean; page_count:number; parse_status:string; parse_warnings:{code:string; page?:number}[]; uploaded_at:string; parsed_at:string|null}
export type Evidence = {id:number; resume_id:number; section:string; field:string; entity_key:string; snippet:string; value:unknown; verification:string; page:number}
export type Parsed = {original_text:string; sections:{section:string; text:string; first_page:number}[]; evidence:Evidence[]}
export type Profile = {profile:{personal:RecordData; education:RecordData[]; experience:RecordData[]; skills:RecordData[]; projects:RecordData[]; certifications:RecordData[]; hackathons:RecordData[]; achievements:string[]}; field_provenance:Record<string,{verification:string;method:string}>; updated_at:string|null}
export type Preferences = {preferences:RecordData; overrides:RecordData}
export type SearchConfig = {roles:string[]; cities:string[]; remote_india:boolean; work_modes:string[]|null; employment_types:string[]; seniority:string[]; posted_within_days:number; page_size:number; max_pages:number; detail_concurrency:number; detail_refresh_hours:number}
export type SearchRun = {id:number; status:string; started_at:string; completed_at:string|null; duration_seconds:number|null; integration_source:string; configuration:SearchConfig; total_reported:number|null; total_is_lower_bound:boolean|null; retrieved:number; inserted:number; updated:number; duplicates:number; failed:number; request_failures:number; ignored_params:string[]; error_summary:string|null; capped:boolean; vacancies_verified:number; queries:{parameters:RecordData; total:number|null; total_is_lower_bound:boolean|null; retrieved:number; status:string; capped:boolean}[]}
export type MatchStats = {jobs:number; assessed_jobs:number; stale:number; eligibility:Record<Eligibility,number>; disposition:Record<string,number>}
export type Overview = {catalog:{jobs:number; vacancy_status:Record<string,number>}; matching:MatchStats; recommended:number; preference_skips:number; new_jobs:number; active_resumes:number; profile:{completed:number; total:number; missing:string[]}; recent_jobs:Job[]; recent_matches:Match[]; recent_runs:SearchRun[]; last_success:SearchRun|null}
export type SettingsData = {search:SearchConfig; weights:Record<string,number>; paid_internships_only:boolean; rest_fallback:boolean}
export type Connection = {status:string; detail:string; tool_count:number}
export type SearchStarted = {run_id:number; status:string; status_url:string}
export type MatchRun = {evaluated:number; reused:number; failed:number; duration_seconds:number}
export class ApiError extends Error { constructor(public status:number, message:string) { super(message) } }
export async function api<T>(path:string, init?:RequestInit):Promise<T> {
  let response:Response
  try { response=await fetch('/api'+path,{cache:'no-store', ...init}) }
  catch(error) { if(error instanceof Error && error.name==='AbortError') throw error; throw new ApiError(0,'The local backend could not be reached. Check that JobPilot is running.') }
  if(!response.ok) {
    const body = await response.json().catch(() => null)
    const detail = body?.detail
    const message = typeof detail==='string' ? detail : detail?.message || (Array.isArray(detail?.fields)
      ? 'Check ' + detail.fields.map((field:{path?:string;field?:string})=>field.path||field.field||'the submitted fields').join(', ')
      : detail?.code?.replaceAll('_',' ') || (Array.isArray(detail)
        ? detail.map((e:{loc:string[];msg:string})=>e.loc.slice(1).join('.') + ' ' + e.msg).join(' · ') : ''))
    throw new ApiError(response.status, message || (response.status===502 || response.status===503 ? 'The local backend is unavailable.' : 'Request failed ('+response.status+').'))
  }
  if (response.status===204) return undefined as T
  return response.json() as Promise<T>
}
export function json(method:string, data?:unknown):RequestInit {
  return {method, ...(data===undefined ? {} : {headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})}
}
export function safeUrl(value?:string|null):string|undefined {
  if(!value) return
  try {const url=new URL(value); if(['https:','http:'].includes(url.protocol) && !url.username && !url.password) return url.href} catch {return}
}
export function queryPath(path:string, params:Record<string,string|number|boolean|null|undefined>):string {
  const query=new URLSearchParams()
  for(const [key,value] of Object.entries(params)) if(value!=='' && value!=null) query.set(key,String(value))
  return path+(query.size?'?'+query.toString():'')
}
export function uploadPdf(file:File,metadata:RecordData) {
  const header=JSON.stringify({filename:file.name,...metadata}).replace(/[^\x20-\x7e]/g,c=>'\\u'+c.charCodeAt(0).toString(16).padStart(4,'0'))
  return api<Resume>('/resumes/upload',{method:'POST',headers:{'Content-Type':'application/pdf','X-Resume-Metadata':header},body:file})
}
export const POLL_MS=2000
export const isRunning=(status?:string)=>status==='queued' || status==='running'

