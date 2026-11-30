import { chromium } from 'playwright-core'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../../', import.meta.url))
const output = resolve(root, 'cache/temp/jobpilot-browser')
mkdirSync(output, {recursive:true})
const baseURL = process.env.JOBPILOT_URL || 'http://127.0.0.1:5173'
const executablePath = process.env.JOBPILOT_EDGE || 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
const context = await chromium.launchPersistentContext(resolve(output,'profile'), {
  executablePath, headless:true, baseURL, viewport:{width:1440,height:960},
  args:['--no-first-run','--disable-background-networking','--disable-sync'],
})
const page=context.pages()[0]||await context.newPage()
const verification={}
const get=async path=>{
  const response=await context.request.get(path)
  if(!response.ok()) throw new Error('Unexpected API status for '+path+': '+response.status())
  return response.json()
}
async function visit(path,heading){
  await page.goto(path)
  await page.getByRole('heading',{name:heading,exact:true}).first().waitFor()
}
try{
  const stats=await get('/api/dashboard/overview')
  await visit('/','Overview')
  await page.getByText('Total jobs',{exact:true}).waitFor()
  const visible=await page.locator('.metric').filter({hasText:'Total jobs'}).locator('strong').textContent()
  if(Number(visible)!==stats.catalog.jobs) throw new Error('Overview count did not match API.')
  verification.overview_jobs=Number(visible)
  await page.screenshot({path:resolve(output,'overview.png'),fullPage:true})
  const catalog=await get('/api/dashboard/jobs')
  await visit('/jobs','Job Explorer')
  const job=catalog.items[0]
  if(job){
    await page.getByRole('link',{name:job.title,exact:true}).first().waitFor()
    await page.screenshot({path:resolve(output,'job-explorer.png'),fullPage:true})
    await page.getByRole('link',{name:job.title,exact:true}).first().click()
    await page.getByRole('heading',{name:'Job description',exact:true}).waitFor()
    verification.real_job_detail=true
  }
  await visit('/review','Manual Review')
  const review=await get('/api/dashboard/decisions?mode=review')
  for(const item of review.items) await page.locator('.list-card').filter({hasText:item.title}).first().waitFor()
  verification.review_jobs=review.total
  await visit('/recommendations','Recommendations')
  const recommendations=await get('/api/recommendations')
  if(!recommendations.total) await page.getByText('No current recommendations',{exact:true}).waitFor()
  verification.recommendations=recommendations.total
  await visit('/skipped','Skipped Jobs')
  const skipped=await get('/api/dashboard/decisions?mode=skipped')
  if(skipped.total) await page.locator('.list-card .reason-list li').first().waitFor()
  verification.skipped_jobs=skipped.total
  await visit('/resumes','Resumes')
  const resumes=await get('/api/resumes')
  for(const resume of resumes.items) await page.getByRole('heading',{name:resume.name,exact:true}).first().waitFor()
  verification.resumes=resumes.total
  const parsedResume=resumes.items.find(resume=>resume.parsed_at)
  if(parsedResume){
    await page.locator('.list-card').filter({hasText:parsedResume.name}).getByRole('button',{name:'Evidence',exact:true}).first().click()
    await page.getByText('Original extracted text',{exact:true}).waitFor()
    await page.getByRole('button',{name:'Close dialog'}).click()
    verification.parsed_evidence_visible=true
  }
  await visit('/profile?section=education','Candidate Profile')
  await page.getByLabel('Institution',{exact:true}).first().waitFor()
  verification.missing_fields_visible=await page.getByText(/fields without values in this section/).count()>0
  await visit('/history','Search History')
  const history=await get('/api/search-runs')
  if(history.items.length) await page.getByRole('link',{name:'Search #'+history.items[0].id,exact:true}).waitFor()
  verification.search_runs=history.total
  if(process.argv.includes('--live-search')){
    await visit('/jobs','Job Explorer')
    await page.getByRole('button',{name:'Find Jobs',exact:true}).click()
    const dialog=page.getByRole('dialog')
    await dialog.getByLabel('Target role groups').fill('AI Engineer, Applied AI Engineer')
    await dialog.getByLabel('Preferred cities').fill('Bengaluru')
    await dialog.getByLabel('Page size').fill('2')
    await dialog.getByLabel('Maximum pages').fill('1')
    await dialog.getByLabel('Evaluate after search').check()
    const request=page.waitForResponse(r=>r.url().endsWith('/api/jobs/ingest')&&r.request().method()==='POST')
    await dialog.getByRole('button',{name:'Start search'}).click()
    const launch=await request
    if(!launch.ok()) throw new Error('Browser ingestion startup status '+launch.status())
    const run=await launch.json()
    const interval=Date.now()+180000
    let stored
    while(Date.now()<interval){
      stored=await get('/api/search-runs/'+run.run_id)
      if(!['queued','running'].includes(stored.status)) break
      await new Promise(resolve=>setTimeout(resolve,2000))
    }
    if(!stored || ['queued','running'].includes(stored.status)) throw new Error('Browser ingestion did not reach a terminal state.')
    if(['completed','partial','degraded'].includes(stored.status)) await page.getByText(/jobs evaluated .* reused/).waitFor({timeout:20000})
    await page.getByRole('link',{name:'Run details'}).waitFor()
    const items=await get('/api/dashboard/jobs?run_id='+run.run_id)
    await visit('/jobs?run_id='+run.run_id,'Job Explorer')
    for(const item of items.items) await page.getByRole('link',{name:item.title,exact:true}).first().waitFor()
    verification.search={id:run.run_id,status:stored.status,retrieved:stored.retrieved,inserted:stored.inserted,updated:stored.updated,failed:stored.failed,request_failures:stored.request_failures,run_jobs:items.total}
  }
  console.log(JSON.stringify(verification,null,2))
}finally{
  await context.close()
}

