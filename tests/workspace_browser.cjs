/* Full user flow against a local provider fixture; no external credentials. */
const {spawn} = require('node:child_process');
const path = require('node:path');
const fs = require('node:fs/promises');
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const root = path.resolve(__dirname,'..');

async function main(){
  const server=spawn(process.env.TABCLINIC_TEST_PYTHON || 'python3',['-B',path.join(__dirname,'browser_server.py')],{cwd:root,stdio:['ignore','pipe','pipe']});
  let stderr='';server.stderr.on('data',chunk=>stderr+=chunk.toString());
  let browser;
  try{
    const endpoint=await new Promise((resolve,reject)=>{
      let buffer='';const timer=setTimeout(()=>reject(new Error('Test server startup timed out')),15000);
      server.stdout.on('data',chunk=>{buffer+=chunk.toString();if(buffer.includes('\n')){clearTimeout(timer);try{resolve(JSON.parse(buffer.split('\n')[0]));}catch(e){reject(e);}}});
      server.on('exit',code=>{clearTimeout(timer);reject(new Error('Test server exited: '+code+' '+stderr));});
    });
    browser=await chromium.launch({headless:true,...(process.env.TABCLINIC_BROWSER_CHANNEL ? {channel:process.env.TABCLINIC_BROWSER_CHANNEL} : {})});
    const page=await browser.newPage({viewport:{width:1440,height:900}});
    const errors=[];page.on('pageerror',e=>errors.push(e.message));
    await page.goto(endpoint.app);
    await page.waitForSelector('.workspace-empty');
    assert.equal(await page.locator('#batchList button').count(),0);
    await page.locator('#modelSettings').click();
    await page.locator('#provider').selectOption('custom');
    await page.locator('#baseUrl').fill(endpoint.model);
    await page.locator('#modelId').fill('checker-a');
    await page.locator('#apiKey').fill('browser-test-credential');
    await page.locator('#settingsForm details summary').click();
    await page.locator('#samplePercent').fill('100');
    await page.locator('#treeCount').fill('2');
    await page.getByRole('button',{name:'Save settings',exact:true}).click();
    await page.waitForFunction(()=>!document.getElementById('settingsDialog').open);
    assert.equal(await page.locator('#apiKey').inputValue(),'');
    async function upload(name,dirty,clean){
      await page.locator('#selectData').click();
      await page.locator('#inputBatch').fill(name);
      await page.locator('#dirtyFile').setInputFiles({name:name+'.csv',mimeType:'text/csv',buffer:Buffer.from(dirty)});
      await page.locator('#uploadForm details summary').click();
      await page.locator('#cleanFile').setInputFiles({name:'reference.csv',mimeType:'text/csv',buffer:Buffer.from(clean)});
      await page.getByRole('button',{name:'Import data',exact:true}).click();
      await page.locator('#runAnalysis').waitFor();
      await page.locator('#runAnalysis').click();
      await page.locator('#mergeBatch').waitFor({timeout:30000});
      await page.locator('#mergeBatch').click();
      await page.waitForFunction(()=>document.querySelector('#runPanel').hidden);
    }
    await upload('January records','id,value\n1,BAD_A\n2,okay\n','id,value\n1,good\n2,okay\n');
    assert.match(await page.locator('#reportCards').innerText(),/2/);
    await page.locator('[data-toggle-node]').first().click();
    assert.equal(await page.locator('.tree-node').count(),3);
    await page.locator('[data-tree-node="root"]').click();
    await page.locator('#nodeInspector details summary').click();
    assert.match(await page.locator('#nodeInspector').innerText(),/rule_fn/);
    await page.locator('#modelSettings').click();
    await page.locator('#modelId').fill('checker-b');
    await page.getByRole('button',{name:'Save settings',exact:true}).click();
    await page.waitForFunction(()=>!document.getElementById('settingsDialog').open);
    await upload('February records','id,value\n3,BAD_A\n4,BAD_B\n5,okay\n','id,value\n3,good\n4,good\n5,okay\n');
    assert.equal(await page.locator('#batchList button').count(),2);
    assert.match(await page.locator('#incrementalPanel').innerText(),/Detection Contributions/);
    assert.match(await page.locator('#reportCards').innerText(),/100.0%/);
    await page.locator('[data-toggle-node]').first().click();
    if(process.env.TABCLINIC_UI_SCREENSHOT)await page.screenshot({path:process.env.TABCLINIC_UI_SCREENSHOT,fullPage:true});
    await page.locator('.comparison-details summary').click();
    assert.match(await page.locator('.incremental-table').innerText(),/Combined\s+2\s+100.0%/);
    await page.locator('.review-box summary').click();
    await page.locator('#reviewNote').fill('Checked');
    await page.getByRole('button',{name:'Confirm',exact:true}).click();
    await page.waitForFunction(()=>document.querySelector('.review-box summary')?.textContent.includes('confirmed'));
    const downloadEvent=page.waitForEvent('download');await page.locator('#export').click();
    const download=await downloadEvent;assert.equal(await download.failure(),null);
    assert.equal(await page.evaluate(()=>localStorage.length),0);
    await page.locator('#batchList button').first().click();
    await page.waitForFunction(()=>document.querySelector('#batchTitle').textContent==='January records');
    await page.locator('.tree-node').first().waitFor();
    assert.match(await page.locator('#batchList button').first().innerText(),/1 error/);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
    await page.setViewportSize({width:760,height:900});
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
    assert.deepEqual(errors,[]);
    console.log('Browser flow passed: empty workspace, settings, two real uploads, assessment, incremental union, tree inspection, review and export.');
  }finally{
    if(browser)await browser.close();server.kill('SIGTERM');
  }
}
main().catch(e=>{console.error(e);process.exitCode=1;});
