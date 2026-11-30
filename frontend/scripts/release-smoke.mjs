import assert from 'node:assert/strict'
import { resolve } from 'node:path'
import { chromium } from 'playwright-core'

const pages={'/':'Overview','/jobs':'Job Explorer','/recommendations':'Recommendations','/review':'Manual Review',
  '/skipped':'Skipped Jobs','/resumes':'Resumes','/profile':'Candidate Profile','/history':'Search History',
  '/settings':'Settings','/applications':'Application Assistant','/tracker':'Applications','/research':'Recruiter Discovery',
  '/automation':'Automation','/notifications':'Notification Center'}
const context=await chromium.launchPersistentContext(resolve('cache/temp/release-browser'),{
  executablePath:process.env.JOBPILOT_EDGE||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  headless:true,baseURL:'http://127.0.0.1:8000',viewport:{width:1440,height:960},
  args:['--no-first-run','--disable-background-networking','--disable-sync'],
})
const page=context.pages()[0]||await context.newPage()
page.setDefaultTimeout(12000)
const durations=[]
try {
  for(const [path,title] of Object.entries(pages)){
    const started=performance.now()
    const response=await page.goto(path)
    assert.equal(response.status(),200)
    await page.getByRole('heading',{name:title,exact:true}).first().waitFor()
    durations.push(Math.round(performance.now()-started))
  }
  await page.goto('/jobs/6')
  await page.getByRole('heading',{name:'Job description',exact:true}).waitFor()
  await page.getByText('Requirement-level evidence',{exact:true}).waitFor()
  const assessments=await context.request.get('/api/jobs/6/match')
  assert(assessments.ok())
  await page.getByRole('link',{name:'Prepare application',exact:true}).click()
  await page.getByRole('heading',{name:'Application Assistant',exact:true}).first().waitFor()
  await page.setViewportSize({width:430,height:860})
  for(const path of ['/','/jobs','/tracker','/automation']){
    await page.goto(path)
    await page.getByRole('heading',{name:pages[path],exact:true}).first().waitFor()
    assert(await page.getByRole('button',{name:'Open navigation'}).isVisible())
  }
  const privatePaths=['/api/profile','/api/resumes','/api/applications','/api/notifications','/api/research/runs']
  for(const path of privatePaths){
    const denied=await context.request.get(path,{headers:{Origin:'https://example.invalid'}})
    assert.equal(denied.status(),403)
    assert.equal(denied.headers()['cache-control'],'no-store')
  }
  console.log(JSON.stringify({routes:Object.keys(pages).length,heading_ms:durations,mobile_routes:4,private_origin_checks:privatePaths.length,
    assessment:(await assessments.json()).eligibility}))
}finally{
  await context.close()
}
