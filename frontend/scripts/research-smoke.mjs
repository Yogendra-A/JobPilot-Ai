import assert from 'node:assert/strict'
import { resolve } from 'node:path'
import { chromium } from 'playwright-core'

const baseURL='http://127.0.0.1:8007'
const context=await chromium.launchPersistentContext(resolve('cache/temp/research-browser'),{
  executablePath:process.env.JOBPILOT_EDGE||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  baseURL,headless:true,args:['--no-first-run','--disable-background-networking','--disable-sync'],
})
const page=context.pages()[0]||await context.newPage()
page.setDefaultTimeout(12000)
try {
  const response=await context.request.get('/api/integrations/freehire/status')
  assert.equal((await response.json()).detail,'Isolated verification')
  const workspace=await context.request.get('/api/research/jobs/1/contacts')
  assert.equal(workspace.headers()['cache-control'],'no-store')
  assert.equal((await workspace.json()).company,'Fictional Catalog Labs')
  const application=await context.request.post('/api/applications',{data:{job_id:1}})
  assert.equal(application.status(),201)
  const {id}=await application.json()
  await page.goto('/research?job=1')
  await page.getByRole('button',{name:'Discover contacts',exact:true}).click()
  await page.getByText('Research run recorded.',{exact:false}).waitFor()
  await page.getByRole('button',{name:'Add contact evidence'}).click()
  await page.getByRole('textbox',{name:'name',exact:true}).fill('Fictional Campus Recruiter')
  await page.getByRole('textbox',{name:'role',exact:true}).fill('Campus recruiter')
  await page.getByRole('textbox',{name:'source url',exact:true}).fill('https://example.invalid/careers')
  await page.getByRole('textbox',{name:'excerpt',exact:true}).fill('Fictional recruiting source for browser tests.')
  await page.getByRole('button',{name:'Save source'}).click()
  await page.getByRole('button',{name:/Fictional Campus Recruiter/}).click()
  await page.getByRole('button',{name:'Confirm employer and contact'}).click()
  await page.getByRole('spinbutton',{name:'Matching application ID'}).fill(String(id))
  await page.getByRole('button',{name:'Save to application'}).click()
  await page.getByText('Linked to application.',{exact:true}).waitFor()
  await page.getByRole('button',{name:'Prepare outreach'}).click()
  const draft=await page.getByRole('textbox',{name:/Local outreach draft/}).inputValue()
  assert.match(draft,/Fictional Catalog Engineer/)
  await page.getByRole("button",{name:"Save outreach version",exact:true}).click()
  await page.getByText(/Version 1/).waitFor()
  await page.getByText('No outreach recorded.',{exact:true}).waitFor()
  await page.getByRole('link',{name:'Application Assistant',exact:true}).last().click()
  await page.getByRole('button',{name:'Prepare outreach'}).waitFor()
  const track=await context.request.get('/api/applications/'+id)
  assert((await track.json()).records.some(item=>item.kind==='contact'))
  const rejected=await context.request.get('/api/research/runs',{headers:{Origin:'https://example.invalid'}})
  assert.equal(rejected.status(),403)
  console.log('Manual discovery, source review, approval, tracker link, local draft, and Assistant handoff verified.')
} finally {
  await context.close()
}
