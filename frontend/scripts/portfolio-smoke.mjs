import assert from 'node:assert/strict'
import {mkdirSync} from 'node:fs'
import {resolve} from 'node:path'
import {chromium} from 'playwright-core'

const output=resolve('docs/assets/screenshots')
const profile=resolve('cache/temp/portfolio-edge')
const browser=await chromium.launchPersistentContext(profile,{
  executablePath:process.env.JOBPILOT_EDGE||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  baseURL:'http://127.0.0.1:8007',viewport:{width:1440,height:960},headless:true,
  args:['--no-first-run','--disable-background-networking','--disable-sync'],
})
const page=browser.pages()[0]||await browser.newPage()
page.setDefaultTimeout(15000)
async function api(path,data){
  const response=data===undefined?await browser.request.get(path):await browser.request.post(path,{data})
  assert(response.ok(),path+' returned '+response.status())
  return response.json()
}
async function shot(path,name,ready){
  await page.goto(path)
  await page.getByText(ready,{exact:true}).first().waitFor()
  await page.screenshot({path:resolve(output,name+'.jpg'),type:'jpeg',quality:83,animations:'disabled'})
}
try {
  assert.equal((await api('/api/integrations/freehire/status')).detail,'Isolated verification')
  const job=await api('/api/jobs/1')
  assert.equal(job.company,'Fictional Catalog Labs')
  mkdirSync(output,{recursive:true})
  await api('/api/matches/evaluate-all',{})
  if(!(await api('/api/applications')).total)await api('/api/applications',{job_id:1,resume_id:1,status:'PREPARING'})
  if(!(await api('/api/research/jobs/1/contacts')).contacts.length){
    const person=await api('/api/research/jobs/1/contacts',{name:'Fictional Campus Recruiter',role:'Campus recruiter',
      employer:job.company,source_url:'https://example.invalid/careers',excerpt:'Fictional hiring source used for this demonstration.'})
    await api('/api/research/contacts/'+person.id+'/approve',{confirmed_identity:true})
  }
  if(!(await api('/api/automation/schedules')).items.length){
    await api('/api/automation/schedules',{name:'Morning discovery',kind:'discovery',times:['08:00'],enabled:false})
    await api('/api/automation/run-now',{kind:'weekly'})
  }
  await shot('/','overview','Total jobs')
  await shot('/jobs','job-explorer',job.title)
  await shot('/jobs/1','eligibility','Requirement-level evidence')
  await page.goto('/applications?job=1')
  await page.getByRole('button',{name:'Generate draft',exact:true}).click()
  await page.getByRole('textbox',{name:'Draft text'}).waitFor()
  await page.screenshot({path:resolve(output,'application-assistant.jpg'),type:'jpeg',quality:83,animations:'disabled'})
  await shot('/tracker','application-tracker',job.title)
  await shot('/research?job=1','recruiter-discovery','Contact candidates')
  await shot('/automation','automation','Morning discovery')
  console.log('Saved seven isolated fictional screenshots.')
}finally{
  await browser.close()
}
