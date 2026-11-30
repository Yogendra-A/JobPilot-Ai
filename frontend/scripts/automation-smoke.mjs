import assert from 'node:assert/strict'
import { resolve } from 'node:path'
import { chromium } from 'playwright-core'

const context=await chromium.launchPersistentContext(resolve('cache/temp/automation-browser'),{
  executablePath:process.env.JOBPILOT_EDGE||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  headless:true,baseURL:'http://127.0.0.1:8007',args:['--no-first-run','--disable-background-networking'],
})
const page=context.pages()[0]||await context.newPage()
page.setDefaultTimeout(12000)
try {
  assert.equal((await (await context.request.get('/api/integrations/freehire/status')).json()).detail,'Isolated verification')
  const response=await context.request.post('/api/applications',{data:{company:'Fixture',title:'Fixture engineer',source:'Referral',application_deadline:'2020-01-01'}})
  assert.equal(response.status(),201)
  await page.goto('/automation')
  await page.getByRole('combobox',{name:/^Manual task/}).selectOption('deadlines')
  const run=page.waitForResponse(r=>r.url().endsWith('/automation/run-now')&&r.request().method()==='POST')
  await page.getByRole('button',{name:'Run now',exact:true}).click()
  assert.equal((await (await run).json()).result.notifications,1)
  await page.getByRole('link',{name:'Notification Center',exact:true}).click()
  await page.getByRole('heading',{name:'Application deadline',exact:true}).waitFor()
  await page.getByRole('button',{name:'Mark all as read'}).click()
  await page.getByText('0 unread local notifications',{exact:true}).waitFor()
  assert.equal((await context.request.get('/api/notifications',{headers:{Origin:'https://example.invalid'}})).status(),403)
  console.log('Automation run, overdue reminder, Notification Center and origin guard verified in Edge.')
} finally {
  await context.close()
}
