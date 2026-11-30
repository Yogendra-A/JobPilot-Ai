import assert from 'node:assert/strict'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'

const root=fileURLToPath(new URL('../../',import.meta.url))
const output=resolve(root,'cache/temp/tracker-smoke-browser')
mkdirSync(output,{recursive:true})
const baseURL=process.env.JOBPILOT_URL||'http://127.0.0.1:8007'
assert.match(baseURL,/^http:\/\/127\.0\.0\.1:\d+$/)
const context=await chromium.launchPersistentContext(resolve(output,'profile'),{
  executablePath:process.env.JOBPILOT_EDGE||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',baseURL,
  headless:true,viewport:{width:1440,height:960},args:['--no-first-run','--disable-background-networking','--disable-sync'],
})
const page=context.pages()[0]||await context.newPage()
page.setDefaultTimeout(12000)
const get=async path=>{
  const response=await context.request.get(path)
  assert.equal(response.status(),200)
  assert.equal(response.headers()['cache-control'],'no-store')
  return response.json()
}
const exact=(name)=>({name,exact:true})
const button=name=>page.getByRole('button',exact(name))
const dialog=()=>page.getByRole('dialog')
async function open(path){await page.goto(path)}
async function saved(name){await dialog().getByRole('button',exact(name)).click();await dialog().waitFor({state:'hidden'})}
try {
  // Every write requires the unique job seeded exclusively by the isolated server.
  const mockStatus=await context.request.get('/api/integrations/freehire/status')
  assert.equal((await mockStatus.json()).detail,'Isolated verification')
  if(process.argv.includes('--verify-restart')){
    const stats=await get('/api/applications/stats')
    assert.equal(stats.submitted,1)
    const listing=await get('/api/applications?limit=10')
    assert.equal(listing.total,2)
    const app=listing.items.find(item=>item.job_id)
    await open('/tracker/'+app.id)
    await page.getByText('Submission snapshot',{exact:true}).waitFor()
    const detail=await get('/api/applications/'+app.id)
    assert.equal(detail.submission_snapshot.resume_snapshot.version,1)
    assert.deepEqual(detail.submission_snapshot.draft_versions,[{draft_id:1,version:2}])
    assert.equal(detail.status,'INTERVIEW')
    console.log('Two records and the submitted resume and draft versions survived restart.')
  } else {
    const existing=await get('/api/applications')
    assert(existing.total===0||(process.argv.includes('--resume-manual')&&existing.total===1&&existing.items[0].title==='Fictional Manual Engineer'))
    if(!existing.total){
    await open('/tracker')
    await button('New application').click()
    await dialog().getByLabel('Company',{exact:true}).fill('Fictional Independent Lab')
    await dialog().getByLabel('Job title',{exact:true}).fill('Fictional Manual Engineer')
    await dialog().getByLabel('Source',{exact:true}).fill('Referral')
    await saved('Save application')
    await page.getByRole('heading',exact('Fictional Manual Engineer')).waitFor()
    }
    await open('/jobs/1')
    await page.getByRole('link',exact('Track application')).click()
    await dialog().getByRole('combobox',{name:/^Resume version/}).selectOption('1')
    await saved('Save application')
    await page.getByRole('heading',exact('Fictional Catalog Engineer')).waitFor()
    const catalogId=Number(page.url().split('/').at(-1))
    await button('Link saved draft').click()
    await dialog().getByRole('combobox',{name:/^Saved draft/}).selectOption('1')
    await dialog().getByRole('combobox',{name:/^Saved version/}).selectOption('2')
    await saved('Link version')
    await button('Record status change').click()
    await dialog().getByRole('combobox',{name:/^New status/}).selectOption('APPLIED')
    await dialog().getByLabel('Submission date',{exact:true}).fill('2025-01-02')
    await dialog().getByRole('button',exact('Record change')).click()
    await page.getByText('submission confirmation required',{exact:true}).waitFor()
    await dialog().getByRole('checkbox').last().check()
    await saved('Record change')
    await page.getByText('Submission snapshot',{exact:true}).waitFor()
    await open('/tracker')
    await page.getByRole('combobox',{name:/^Move Fictional Catalog Engineer/}).selectOption('INTERVIEW')
    await dialog().getByLabel('Event date, if known',{exact:true}).fill('2025-01-04')
    await saved('Record change')
    await open('/tracker/'+catalogId)
    for(const [name,kind,start,due] of [
      ['Fictional coding task','coding_test',null,'2025-01-05'],
      ['Fictional technical round','technical_interview','2030-01-02T10:00:00+05:30',null],
      ['Fictional final round','final_interview','2030-01-03T13:00:00+05:30',null],
    ]){
      await button('Add stage').click()
      await dialog().getByLabel('Stage name',{exact:true}).fill(name)
      await dialog().getByRole('combobox',{name:/^Stage type/}).selectOption(kind)
      if(start)await dialog().getByLabel('Scheduled start',{exact:true}).fill(start)
      if(due)await dialog().getByLabel('Deadline',{exact:true}).fill(due)
      await saved('Save stage')
    }
    await button('Add follow-up').click()
    await dialog().getByLabel('Purpose',{exact:true}).fill('Fictional reminder')
    await dialog().getByLabel('Due',{exact:true}).fill('2025-01-06')
    await saved('Save follow-up')
    const timeline=await get('/api/applications/'+catalogId+'/timeline')
    assert(timeline.items.some(event=>event.kind==='application_submitted'))
    assert(timeline.items.some(event=>event.kind==='draft_linked'&&event.references.version===2))
    const stats=await get('/api/applications/stats')
    assert.equal(stats.submitted,1)
    assert.equal(stats.assessments_pending,1)
    assert.equal(stats.interviews_scheduled,2)
    assert.equal(stats.overdue_followups,1)
    assert.equal(stats.interview.count,1)
    assert.equal(stats.response.rate,null)
    const tasks=await get('/api/applications/tasks?overdue=true')
    assert.equal(tasks.total,2)
    await open('/tracker')
    const download=page.waitForEvent('download')
    await button('Export CSV').click()
    const file=await download
    await file.saveAs(resolve(output,'applications.csv'))
    await page.getByRole('link',exact('Fictional Catalog Engineer')).waitFor()
    await page.screenshot({path:resolve(output,'tracker.png'),fullPage:true})
    const rejected=await context.request.get('/api/applications',{headers:{origin:'https://example.invalid'}})
    assert.equal(rejected.status(),403)
    console.log(JSON.stringify({records:2,confirmed_submissions:stats.submitted,timeline:timeline.total,stages:3,
      interviews:stats.interviews_scheduled,overdue_tasks:tasks.total,csv:true,cross_origin:rejected.status()}))
  }
} finally {
  await context.close()
}
