import assert from 'node:assert/strict'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'

const root=fileURLToPath(new URL('../../',import.meta.url))
const output=resolve(root,'cache/temp/application-smoke')
const baseURL=process.env.JOBPILOT_URL||'http://127.0.0.1:8000'
assert.match(baseURL,/^http:\/\/127\.0\.0\.1:\d+$/)
mkdirSync(output,{recursive:true})
const receipt=resolve(output,'receipt.json')
const context=await chromium.launchPersistentContext(resolve(output,'profile'),{
  executablePath:process.env.JOBPILOT_EDGE||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  baseURL,headless:true,viewport:{width:1440,height:960},
  args:['--no-first-run','--disable-background-networking','--disable-sync'],
})
const page=context.pages()[0]||await context.newPage()
async function request(path, data) {
  const result=data===undefined?await context.request.get(path):await context.request.post(path,{data})
  assert(result.ok(),path+' returned '+result.status())
  assert.equal(result.headers()['cache-control'],'no-store')
  return result.json()
}
try {
  if(process.argv.includes('--verify-restart')){
    const {job,draft}=JSON.parse(readFileSync(receipt,'utf8'))
    const item=await request('/api/application-drafts/'+draft)
    assert.equal(item.version,2)
    assert.match(item.text,/Reviewed locally\.$/)
    await page.goto('/applications?job='+job)
    await page.getByRole('button',{name:'Hiring-team application email · v2'}).first().click()
    assert.match(await page.getByLabel('Draft text').inputValue(),/Reviewed locally\.$/)
    console.log('Saved edit and both revisions survived restart.')
  } else if(process.argv.includes('--create')||process.argv.includes('--continue')){
    const results=await request('/api/matches/evaluate-all',{})
    assert.equal(results.failed,0)
    const ineligible=await request('/api/matches?eligibility=INELIGIBLE&stale=false')
    assert(ineligible.items.length)
    const job=ineligible.items[0].job_id
    await page.goto('/jobs/'+job)
    await page.getByRole('link',{name:'Prepare application'}).click()
    await page.getByText('Confirmed eligibility failures',{exact:true}).waitFor()
    const profile=await request('/api/profile')
    const portfolio=[]
    let email
    async function generate(type,question){
      await page.getByLabel('Material type').selectOption(type)
      if(question) await page.getByRole('textbox',{name:'Application question',exact:true}).fill(question)
      const response=page.waitForResponse(res=>res.url().endsWith('/api/application-drafts/generate')&&res.request().method()==='POST')
      await page.getByRole('button',{name:'Generate draft',exact:true}).click()
      const result=await response
      assert.equal(result.status(),201)
      const draft=await result.json()
      assert(draft.warnings.includes('This job is ineligible.'))
      verifyFacts(draft,type)
      await page.getByLabel('Draft text').waitFor()
      return draft
    }
    function verifyFacts(draft,type) {
      for (const fact of draft.evidence) {
        const key=fact.field.split('.')
        const entry=key.reduce((value,part)=>value?.[part],profile.profile)
        assert(entry!=null)
        assert(draft.text.includes(fact.claim))
        if(key[0]==='skills') assert.equal(profile.profile.skills[Number(key[1])].verification,'confirmed')
        else assert.equal(profile.field_provenance[key[0]]?.verification,'confirmed')
        if(key[0]==='experience'&&fact.claim.includes('interned')) assert.equal(entry.employment_type,'internship')
      }
      portfolio.push({type,characters:Array.from(draft.generated_text).length,confirmed_references:draft.evidence.length})
    }
    if(process.argv.includes('--continue')){
      const {items}=await request('/api/application-drafts?job_id='+job)
      email=items.find(item=>item.settings.material==='email'&&item.version===2&&item.text.endsWith('Reviewed locally.'))
      assert(email)
      for(const type of ['email','cover_letter','linkedin_message']){
        const draft=items.find(item=>item.settings.material===type)
        assert(draft?.text)
        verifyFacts(draft,type)
      }
    } else {
      email=await generate('email')
      assert(email.text)
      await page.getByLabel('Draft text').fill(email.text+'\n\nReviewed locally.')
      const edit=page.waitForResponse(res=>res.url().endsWith('/api/application-drafts/'+email.draft_id)&&res.request().method()==='PATCH')
      await page.getByRole('button',{name:'Save draft',exact:true}).click()
      assert.equal((await edit).status(),200)
      await page.getByText('Draft version saved locally.').waitFor()
      for(const type of ['cover_letter','linkedin_message']) assert((await generate(type)).text)
    }
    assert((await generate('custom','What is your recorded graduation date?')).text)
    const sensitive=await generate('custom','Are you authorized to work in India, and what salary do you expect?')
    assert.equal(sensitive.text,'')
    assert(sensitive.warnings.some(item=>item.includes('Candidate input required')))
    await page.getByLabel('Export format').selectOption('json')
    const exported=page.waitForResponse(res=>res.url().endsWith('/export')&&res.request().method()==='POST')
    await page.getByRole('button',{name:'Export saved version'}).click()
    const exportResponse=await exported
    assert.equal(exportResponse.status(),201)
    const {filename}=await exportResponse.json()
    const answers=JSON.parse(readFileSync(resolve(root,'data/applications/exports',filename),'utf8'))
    assert(answers.some(item=>item.question.includes('graduation')&&item.answer))
    assert(answers.some(item=>item.question.includes('authorized')&&!item.answer))
    const rejected=await context.request.get('/api/application-drafts/'+email.draft_id,{headers:{Origin:'https://example.invalid'}})
    assert.equal(rejected.status(),403)
    writeFileSync(receipt,JSON.stringify({job,draft:email.draft_id}))
    console.log(JSON.stringify({job,portfolio,export_verified:true,cross_origin_status:rejected.status()}))
  } else {
    throw new Error('Choose --create or --verify-restart.')
  }
} finally {
  await context.close()
}
