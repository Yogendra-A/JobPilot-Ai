import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { FileSearch, FileText, Pencil, Plus, Trash2, Upload } from 'lucide-react'
import { api, json, uploadPdf, type Evidence, type Page, type Parsed, type Preferences, type Profile, type RecordData, type Resume } from './api'
import { employment, OptionGroup, split, workModes } from './search'
import { Badge, Button, dateText, Empty, ErrorNotice, label, Loading, Modal, PageHeader, Panel, SelectField } from './ui'

const resumeTypes:[string,string][]=[['AI_ML','AI / ML'],['SOFTWARE_ENGINEERING','Software engineering'],['GENERAL','General'],['CUSTOM','Custom']]
const activeLabels=['Active','Inactive']
const display=(value:unknown):string=>Array.isArray(value)?value.map(display).join(', '):value!=null&&typeof value==='object'?JSON.stringify(value):value==null?'':String(value)
export function ResumePage() {
  const client=useQueryClient()
  const query=useQuery({queryKey:['resumes'],queryFn:()=>api<Page<Resume>>('/resumes')})
  const [edit,setEdit]=useState<Resume|null>(null)
  const [upload,setUpload]=useState(false)
  const [parsed,setParsed]=useState<Resume|null>(null)
  const [remove,setRemove]=useState<Resume|null>(null)
  const [message,setMessage]=useState('')
  const refresh=()=>void client.invalidateQueries()
  const parse=useMutation({mutationFn:(id:number)=>api<Resume>('/resumes/'+id+'/parse',json('POST')),onSuccess:(result)=>{setMessage('Resume #'+result.id+' · '+label(result.parse_status));refresh()}})
  const toggle=useMutation({mutationFn:(resume:Resume)=>api<Resume>('/resumes/'+resume.id,json('PATCH',{active:!resume.active})),onSuccess:refresh})
  const deletion=useMutation({mutationFn:(id:number)=>api<{files_removed:boolean}>('/resumes/'+id,json('DELETE')),onSuccess:result=>{setRemove(null);setMessage(result.files_removed?'Resume version deleted.':'Version removed. A local file could not be removed.');refresh()}})
  return <>
    <PageHeader title="Resumes" description="Manage your local PDF versions and review the evidence available for matching." actions={<Button kind="primary" onClick={()=>setUpload(true)}><Upload size={16}/> Upload PDF</Button>}/>
    <ErrorNotice error={query.error||parse.error||toggle.error}/>{message&&<div className="notice" role="status">{message}</div>}
    {query.isPending?<Loading/>:query.data?.items.length?<div className="list-cards">{query.data.items.map(resume=><Panel className="list-card" key={resume.id}><div className="panel-body">
      <span className="icon-box indigo"><FileText size={20}/></span><div className="grow">
        <div className="detail-meta"><Badge value={activeLabels[resume.active?0:1]}/><Badge value={resume.parse_status}/><span className="tag">#{resume.id}</span></div>
        <h2>{resume.name}</h2><p>{resumeTypes.find(([key])=>key===resume.resume_type)?.[1]||label(resume.resume_type)} · {resume.version_label||'No version label'} · {resume.page_count} pages</p>
        <p>Uploaded {dateText(resume.uploaded_at,true)} · Parsed {dateText(resume.parsed_at,true)}</p>
        <div className="tag-list">{resume.target_roles.map(role=><span className="tag" key={role}>{role}</span>)}</div>
        <p>{resume.parse_warnings.length?resume.parse_warnings.map(warning=>label(warning.code)+(warning.page?' (page '+warning.page+')':'')).join(' · '):'No parsing warnings'}</p>
      </div><div className="actions">
        <Button onClick={()=>setEdit(resume)}><Pencil size={15}/> Edit</Button>
        <Button disabled={toggle.isPending} onClick={()=>toggle.mutate(resume)}>{resume.active?'Deactivate':'Activate'}</Button>
        <Button disabled={parse.isPending} onClick={()=>parse.mutate(resume.id)}>{parse.isPending&&parse.variables===resume.id?'Parsing…':resume.parsed_at?'Reparse':'Parse'}</Button>
        <Button disabled={!resume.parsed_at} onClick={()=>setParsed(resume)}><FileSearch size={15}/> Evidence</Button>
        <Button kind="danger" aria-label={'Delete '+resume.name} onClick={()=>{deletion.reset();setRemove(resume)}}><Trash2 size={15}/></Button>
      </div>
    </div></Panel>)}</div>:query.data&&<Panel><Empty title="No resumes uploaded">Upload a PDF to create your first resume version.</Empty></Panel>}
    <div className="mt-3"><Link className="text-link" to="/profile?section=conflicts">Review profile conflicts</Link></div>
    {(edit||upload)&&<ResumeForm initial={edit} onClose={()=>{setEdit(null);setUpload(false)}} onSaved={()=>{setEdit(null);setUpload(false);refresh()}}/>}
    {parsed&&<ParsedDialog resume={parsed} onClose={()=>setParsed(null)}/>}
    {remove&&<Modal title="Delete resume version" onClose={()=>setRemove(null)}><div className="dialog-body">
      <ErrorNotice error={deletion.error}/><p>Delete <strong>{remove.name}</strong> (#{remove.id})? Its extracted evidence will be removed. Confirmed profile data remains available.</p>
      <div className="form-actions"><Button onClick={()=>setRemove(null)}>Cancel</Button><Button kind="danger" disabled={deletion.isPending} onClick={()=>deletion.mutate(remove.id)}>Delete version</Button></div>
    </div></Modal>}
  </>
}
function ResumeForm({initial,onClose,onSaved}:{initial:Resume|null;onClose:()=>void;onSaved:()=>void}) {
  const [file,setFile]=useState<File>()
  const [name,setName]=useState(initial?.name||'')
  const [type,setType]=useState(initial?.resume_type||'GENERAL')
  const [version,setVersion]=useState(initial?.version_label||'')
  const [roles,setRoles]=useState(initial?.target_roles.join(', ')||'')
  const [active,setActive]=useState(initial?.active??true)
  const [reuse,setReuse]=useState(false)
  const [error,setError]=useState<Error>()
  const mutation=useMutation({mutationFn:async()=>{
    const payload={name,resume_type:type,version_label:version||null,active,...(initial||roles?{target_roles:split(roles)}:{})}
    return initial?api<Resume>('/resumes/'+initial.id,json('PATCH',payload)):uploadPdf(file!,{...payload,reuse})
  },onSuccess:onSaved})
  function submit(e:FormEvent){
    e.preventDefault()
    if(!initial&&(!file||!file.name.toLowerCase().endsWith('.pdf')||file.size>10*1024*1024)){setError(new Error('Choose a PDF up to 10 MiB.'));return}
    setError(undefined);mutation.mutate()
  }
  return <Modal title={initial?'Edit resume version':'Upload PDF'} onClose={onClose}><form className="dialog-body" onSubmit={submit}>
    <ErrorNotice error={error||mutation.error}/>
    <div className="form-grid">
      {!initial&&<label className="field wide"><span id="resume-file-label">PDF file</span><input type="file" aria-labelledby="resume-file-label" aria-describedby="resume-file-hint" accept=".pdf,application/pdf" required onChange={e=>{const selected=e.target.files?.[0];setFile(selected);if(!name&&selected)setName(selected.name.replace(/\.pdf$/i,''))}}/><small id="resume-file-hint">Local files only · 10 MiB maximum</small></label>}
      <label className="field"><span>Resume name</span><input required maxLength={200} value={name} onChange={e=>setName(e.target.value)}/></label>
      <SelectField name="Resume type" value={type} options={resumeTypes} empty="" onChange={setType}/>
      <label className="field"><span>Version label</span><input value={version} onChange={e=>setVersion(e.target.value)}/></label>
      <label className="field"><span>Target roles</span><input placeholder="Comma-separated roles" value={roles} onChange={e=>setRoles(e.target.value)}/></label>
      <label className="field-check"><input type="checkbox" checked={active} onChange={e=>setActive(e.target.checked)}/> Active version</label>
      {!initial&&<label className="field-check"><input type="checkbox" checked={reuse} onChange={e=>setReuse(e.target.checked)}/> Reuse an identical PDF</label>}
    </div><div className="form-actions"><Button onClick={onClose}>Cancel</Button><Button type="submit" kind="primary" disabled={mutation.isPending}>{mutation.isPending?'Saving…':initial?'Save version':'Upload PDF'}</Button></div>
  </form></Modal>
}
function ParsedDialog({resume,onClose}:{resume:Resume;onClose:()=>void}) {
  const query=useQuery({queryKey:['resumes','parsed',resume.id],queryFn:()=>api<Parsed>('/resumes/'+resume.id+'/parsed')})
  return <Modal title={'Extracted evidence · Resume #'+resume.id} onClose={onClose}><div className="dialog-body">{query.isPending?<Loading/>:<ErrorNotice error={query.error}/>}
    {query.data&&<><details className="subcard"><summary>Original extracted text</summary><pre className="description">{query.data.original_text}</pre></details>
      {query.data.sections.map((section,index)=><details className="subcard" key={index}><summary>{label(section.section)} · page {section.first_page}</summary><pre className="description">{section.text}</pre></details>)}
      <h3 className="section-title">Extracted fields</h3><EvidenceList items={query.data.evidence}/><Link className="text-link" to="/profile" onClick={onClose}>Review suggestions in Candidate Profile</Link>
    </>}
  </div></Modal>
}

type Field=[string,string,('number'|'list'|'long'|'bool'|'nullable_bool')?]
const fields:Record<string,Field[]>={
 personal:[['name','Candidate name'],['email','Email'],['phone','Phone'],['current_location','Current location'],['github_url','GitHub URL'],['linkedin_url','LinkedIn URL'],['portfolio_url','Portfolio URL'],['career_level','Career level'],['work_authorized_countries','Work authorization country codes','list'],['experience_history_complete','Work history is explicitly complete','nullable_bool']],
 education:[['institution','Institution'],['degree','Degree'],['field_of_study','Field of study'],['start_date','Start date (YYYY-MM)'],['graduation_date','Graduation date (YYYY-MM)'],['graduation_status','Graduation status'],['cgpa','CGPA','number'],['cgpa_scale','CGPA scale','number'],['percentage','Academic percentage','number']],
 experience:[['organization','Organization'],['role','Role'],['employment_type','Employment type'],['start_date','Start date (YYYY-MM)'],['end_date','End date (YYYY-MM)'],['technologies','Technologies','list'],['responsibilities','Responsibilities','list'],['achievements','Achievements','list'],['evidence','Evidence notes','long']],
 skills:[['original_name','Skill label'],['normalized_name','Canonical name'],['category','Category'],['proficiency','Self-reported proficiency'],['verification','Verification'],['evidence','Evidence notes','long']],
 projects:[['name','Project name'],['description','Description','long'],['technologies','Technologies','list'],['individual_contribution','Individual contribution','long'],['achievements','Achievements','list'],['github_url','GitHub URL'],['demo_url','Demo URL'],['start_date','Start date (YYYY-MM)'],['end_date','End date (YYYY-MM)'],['evidence','Evidence source','long']],
 certifications:[['name','Credential'],['issuer','Issuer'],['date','Date (YYYY-MM)'],['credential_url','Credential URL'],['credential_id','Credential ID'],['evidence','Evidence notes','long']],
 hackathons:[['name','Event'],['issuer','Organizer'],['date','Date (YYYY-MM)'],['project_name','Project name'],['track','Track'],['participation_type','Participation or achievement'],['credential_url','Credential URL'],['credential_id','Credential ID'],['evidence','Evidence notes','long']],
}
const optionFields:Record<string,(string|[string,string])[]>={employment_type:employment,verification:['unverified','confirmed'],graduation_status:['graduated','enrolled','in progress','not enrolled'],
 category:['Programming','Backend','Frontend','Databases','Cloud','DevOps','Machine Learning','Generative AI','Computer Vision','Audio AI','Software Engineering','Automation']}
function EditField({field,value,onChange,provenance}:{field:Field;value:unknown;onChange:(value:unknown)=>void;provenance?:string}) {
  const [key,title,type]=field
  if(type==='bool'||type==='nullable_bool') return <SelectField name={title} value={value==null?'':String(value)} empty="Unspecified" options={ [['true','Yes'],['false','No']] } onChange={input=>onChange(input===''?null:input==='true')}/>
  if(optionFields[key]) return <SelectField name={title} value={display(value)} empty="Unspecified" options={optionFields[key].map(option=>typeof option==='string'?[option,key==='category'?option:label(option)]:option)} onChange={input=>onChange(input||null)}/>
  const inputProps={value:display(value),onChange:(event:React.ChangeEvent<HTMLInputElement|HTMLTextAreaElement>)=>{
    const text=event.target.value
    onChange(type==='number'?(text===''?null:Number(text)):text||null)
  }}
  return <label className={'field '+(type==='long'?'wide':'')}><span>{title}{provenance?' · '+label(provenance):''}</span>{type==='long'?<textarea rows={3} {...inputProps}/>:<input type={type==='number'?'number':key==='email'?'email':'text'} step={type==='number'?'any':undefined} {...inputProps}/>}</label>
}
function prepare(record:RecordData, definitions:Field[], clearLists=false):RecordData {
  return Object.fromEntries(definitions.filter(([key])=>key in record).map(([key,,type])=>[
    key,type==='list'&&typeof record[key]==='string'?split(record[key]):type==='list'&&clearLists&&record[key]===null?[]:record[key],
  ]))
}
type EvidenceGroup={group:string;entity_key:string;fields:Record<string,Evidence[]>}
type Conflict={field:string;entity_key:string;evidence:Evidence[]}

function EvidenceList({items,onUse,selected=[]}:{items:Evidence[];onUse?:(evidence:Evidence)=>void;selected?:number[]}) {
  return items.length?<div className="evidence-list">{items.map(item=><div className="subcard" key={item.id}>
    <div className="detail-meta"><Badge value={item.verification}/><span className="tag">Resume #{item.resume_id} · page {item.page}</span></div>
    <strong>{label(item.field.split('.')[1])}</strong><p className="mt-1">{display(item.value)}</p><p className="tiny">{label(item.section)} · {item.snippet}</p>
    {onUse&&<Button className="mt-2" disabled={selected.includes(item.id)} onClick={()=>onUse(item)}>{selected.includes(item.id)?'Selected for confirmation':'Use suggestion'}</Button>}
  </div>)}</div>:<Empty title="No extracted suggestions"/>
}
export function ProfilePage() {
  const [params,setParams]=useSearchParams()
  const section=params.get('section')||'personal'
  const query=useQuery({queryKey:['profile'],queryFn:()=>api<Profile>('/profile')})
  const evidence=useQuery({queryKey:['profile','evidence'],queryFn:()=>api<{items:EvidenceGroup[]}>('/dashboard/profile-evidence')})
  const conflicts=useQuery({queryKey:['profile','conflicts'],queryFn:()=>api<{items:Conflict[]}>('/profile/conflicts')})
  const profile=query.data?.profile
  const gaps=profile?[
    ['education','Graduation status',profile.education.some(row=>Boolean(row.graduation_status))],
    ['education','Academic percentage',profile.education.some(row=>row.percentage!=null)],
    ['personal','Work authorization',Array.isArray(profile.personal.work_authorized_countries)&&profile.personal.work_authorized_countries.length>0],
    ['skills','Confirmed technical skills',profile.skills.some(row=>row.verification==='confirmed')],
    ['projects','Curated projects',profile.projects.length>0],
    ['certifications','Certifications',profile.certifications.length>0],
    ['hackathons','Hackathon evidence',profile.hackathons.length>0],
  ] as const:[]
  const sections=[['personal','Personal'],['education','Education'],['experience','Experience'],['skills','Skills'],['projects','Projects'],['certifications','Certifications'],['hackathons','Hackathons'],['preferences','Preferences'],['conflicts','Conflicts']]
  return <>
    <PageHeader title="Candidate Profile" description="Review confirmed information and decide which extracted evidence to use."/>
        {!!gaps.length&&<details className="subcard"><summary>Profile completion checklist · {gaps.filter(([, , present])=>!present).length} to review</summary>
      <ul className="reason-list">{gaps.map(([section,field,present])=><li key={field}><Link className="text-link" to={'/profile?section='+section}>{field}</Link> · {present?'Recorded':'Unrecorded'}</li>)}</ul>
      <p>Confirm fields that apply to you. Reevaluate stale matches from Job Explorer after saving changes.</p>
    </details>}
    <nav className="tabbar" aria-label="Profile sections">{sections.map(([id,name])=><Button key={id} className={section===id?'selected':''} aria-pressed={section===id} onClick={()=>setParams({section:id})}>{name}{id==='conflicts'&&conflicts.data?' ('+conflicts.data.items.length+')':''}</Button>)}</nav>
    <ErrorNotice error={query.error||evidence.error||conflicts.error}/>
    {section==='preferences'?<PreferenceEditor/>:section==='conflicts'?<Panel title="Conflicting evidence"><div className="panel-body">{conflicts.isPending?<Loading/>:conflicts.data?.items.length?conflicts.data.items.map(conflict=><div key={conflict.field+conflict.entity_key}><h3 className="section-title">{label(conflict.field.split('.')[1])}</h3><EvidenceList items={conflict.evidence}/><Link className="text-link" to={'/profile?section='+conflict.field.split('.')[0]}>Review affected field</Link></div>):<Empty title="No conflicts detected"/>}</div></Panel>:
      query.isPending?<Loading/>:query.data&&fields[section]&&<ProfileEditor key={section} section={section} data={query.data} evidence={evidence.data?.items.filter(item=>item.group===section).flatMap(item=>Object.values(item.fields).flat())||[]}/>}
  </>
}
function ProfileEditor({section,data,evidence}:{section:string;data:Profile;evidence:Evidence[]}) {
  const client=useQueryClient()
  const personal=section==='personal'
  const definitions=fields[section]
  const [rows,setRows]=useState<RecordData[]>(()=>personal?[data.profile.personal]:((data.profile[section as keyof Profile['profile']]||[]) as RecordData[]))
  const [selected,setSelected]=useState<Evidence[]>([])
  const [message,setMessage]=useState('')
  const [touched,setTouched]=useState<Set<string>>(new Set())
  const mutation=useMutation({mutationFn:(payload:RecordData)=>api<Profile>('/profile',json('PATCH',payload)),onSuccess:updated=>{
    setRows(personal?[updated.profile.personal]:updated.profile[section as keyof Profile['profile']] as RecordData[])
    setTouched(new Set());setSelected([]);setMessage('Profile saved. Related assessments may need reevaluation.')
    client.setQueryData(['profile'],updated);void client.invalidateQueries()
  }})
  const mark=(key:string)=>setTouched(previous=>new Set([...previous,key]))
  function edit(index:number,key:string,value:unknown) {
    setRows(list=>list.map((row,i)=>i===index?{...row,[key]:value}:row));setSelected([]);mark(key)
  }
  function useEvidence(item:Evidence) {
    const key=item.field.split('.')[1]
    if(!(definitions.some(([field])=>field===key)||(section==='skills'&&key==='name'))){setMessage('Use this evidence as a reference when editing the form.');return}
    let position=0
    let patch:RecordData={[key]:item.value}
    if(!personal){
      const identity=section==='education'?'institution':section==='experience'?'organization':section==='skills'?'normalized_name':'name'
      const [entity,kind]=item.entity_key.split('|')
      position=rows.findIndex(row=>display(row[identity]||row.original_name).trim().toLowerCase()===entity&&(!kind||kind==='unknown'||row.employment_type===kind))
      if(section==='skills'&&item.value&&typeof item.value==='object'){
        const source=item.value as RecordData
        patch={original_name:source.original_name,normalized_name:source.normalized_name}
      }else if(position<0&&key!==identity){setMessage('First add or select the matching '+label(identity).toLowerCase()+'. Then use this suggestion.');return}
      if(position<0&&section==='experience'&&kind&&kind!=='unknown') patch.employment_type=kind
    }
    const definition=definitions.find(([field])=>field===key)
    if(definition?.[2]==='list'&&typeof item.value==='string') patch[key]=[item.value]
    setRows(current=>position<0?[...current,patch]:current.map((row,i)=>i===position?{...row,...patch}:row))
    mark(key)
    setSelected(current=>[...current.filter(other=>other.field!==item.field||other.entity_key!==item.entity_key),item])
    setMessage('Suggestion copied into the form. Save to confirm it.')
  }
  function submit(e:FormEvent){
    e.preventDefault()
    if(!touched.size) return
    const prepared=rows.map(row=>prepare(row,definitions,!personal))
    const patch=personal?Object.fromEntries(Object.entries(prepared[0]).filter(([key])=>touched.has(key))):prepared
    mutation.mutate({[section]:patch,confirm_evidence_ids:selected.map(item=>item.id)})
  }
  const missing=definitions.filter(([key])=>!rows.some(row=>row[key]!==null&&row[key]!==undefined&&row[key]!==''&&(!Array.isArray(row[key])||row[key].length))).map(([,title])=>title)
  return <div className="profile-grid"><Panel title={label(section)} aside={<Badge value={data.field_provenance[section]?.verification||'Editable'}/>}><form className="panel-body" onSubmit={submit}>
    <ErrorNotice error={mutation.error}/>{message&&<div className="notice">{message}</div>}
    {missing.length>0&&<details className="subcard"><summary>{missing.length} fields without values in this section</summary><p className="muted mt-2">{missing.join(', ')}. Optional fields can remain blank.</p></details>}
    {rows.map((row,index)=><div key={index} className={personal?'':'subcard'}>{!personal&&<div className="actions justify-between mb-2"><strong>{label(section)} entry {index+1}</strong><Button kind="ghost" onClick={()=>{setRows(rows.filter((_,i)=>i!==index));setSelected([]);mark(section)}}>Remove entry</Button></div>}
      <div className="form-grid">{definitions.map(field=><EditField key={field[0]} field={field} value={row[field[0]]} provenance={personal?data.field_provenance['personal.'+field[0]]?.method:undefined} onChange={value=>edit(index,field[0],value)}/>)}</div>
    </div>)}
    {!personal&&<Button className="mt-2" onClick={()=>{setRows([...rows,{}]);mark(section)}}><Plus size={15}/> Add entry</Button>}
    <div className="form-actions"><Button type="submit" kind="primary" disabled={mutation.isPending||!touched.size}>{mutation.isPending?'Saving…':'Save profile section'}</Button></div>
  </form></Panel><Panel title="Extracted suggestions" aside={<span className="tiny">{evidence.length} evidence rows</span>}><div className="panel-body"><p className="muted mb-3">Suggestions are separate from the editable profile until you confirm them.</p><EvidenceList items={evidence} onUse={useEvidence} selected={selected.map(item=>item.id)}/></div></Panel></div>
}

const preferenceFields:Field[]=[['target_roles','Target roles','list'],['preferred_locations','Preferred locations','list'],['max_preferred_experience_years','Maximum preferred experience (years)','number'],['joining_availability','Joining availability'],['available_from','Available from (YYYY-MM-DD)'],['relocation_preference','Relocation preference'],['remote_work_eligibility','Remote work eligible country codes','list'],['internship_min_months','Minimum internship duration (months)','number'],['internship_max_months','Maximum internship duration (months)','number'],['paid_internships_only','Paid internships only','nullable_bool']]
export function PreferenceEditor() {
  const query=useQuery({queryKey:['profile','preferences'],queryFn:()=>api<Preferences>('/profile/preferences')})
  return <Panel title="Job and location preferences">{query.isPending?<Loading/>:query.isError?<ErrorNotice error={query.error}/>:query.data&&<PreferenceForm data={query.data}/>}</Panel>
}
function PreferenceForm({data}:{data:Preferences}) {
  const client=useQueryClient()
  const [values,setValues]=useState<RecordData>(data.preferences)
  const [dirty,setDirty]=useState<Set<string>>(new Set())
  const [notice,setNotice]=useState('')
  const mutation=useMutation({mutationFn:(patch:RecordData)=>api<Preferences>('/profile/preferences',json('PATCH',patch)),
    onSuccess:result=>{setNotice('Preferences saved. Existing assessments may be stale.');setValues(result.preferences);setDirty(new Set());client.setQueryData(['profile','preferences'],result);void client.invalidateQueries()}})
  function set(key:string,value:unknown){setValues(previous=>({...previous,[key]:value}));setDirty(previous=>new Set([...previous,key]))}
  function submit(e:FormEvent){
    e.preventDefault()
    const selected=Object.fromEntries(Object.entries(values).filter(([key])=>dirty.has(key)))
    mutation.mutate({...selected,...prepare(selected,preferenceFields)})
  }
  return <form className="panel-body" onSubmit={submit}>
    <ErrorNotice error={mutation.error}/>{notice&&<div className="notice good" role="status">{notice}</div>}
    <div className="form-grid">{preferenceFields.map(field=><EditField key={field[0]} field={field} value={values[field[0]]} onChange={value=>set(field[0],value)}/>)}
      <div className="wide"><OptionGroup title="Preferred work modes" options={workModes} selected={(values.work_modes as string[]|null)||[]} onChange={value=>set('work_modes',value.length?value:null)}/></div>
      <div className="wide"><OptionGroup title="Preferred employment types" options={employment} selected={(values.employment_types as string[]|null)||[]} onChange={value=>set('employment_types',value.length?value:null)}/></div>
      <fieldset className="wide subcard"><legend>Minimum compensation (optional)</legend><div className="form-grid">{(['amount','currency','period'] as const).map(key=>{
        const salary=(values.minimum_compensation||{}) as RecordData
        const value=salary[key]
        return <EditField key={key} field={[key,label(key),key==='amount'?'number':undefined]} value={value} onChange={input=>set('minimum_compensation',{...salary,[key]:input})}/>
      })}<Button onClick={()=>set('minimum_compensation',null)}>Clear minimum compensation</Button></div></fieldset>
    </div>
    <div className="form-actions"><Button type="submit" kind="primary" disabled={mutation.isPending||!dirty.size}>Save preferences</Button></div>
  </form>
}

