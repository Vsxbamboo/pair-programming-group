// Own local application only: delayed response and process-restart recovery.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const {spawn}=require('child_process');const fs=require('fs');const path=require('path');
const dest=path.resolve(__dirname,'..'),root=path.resolve(__dirname,'../../../..');
const python=process.env.TEST_PYTHON||'C:/E/projects/pair-programming-group/.venv/bin/python.exe';
const sleep=ms=>new Promise(r=>setTimeout(r,ms));let server,browser;const results=[],errors=[];
async function start(){server=spawn(python,[path.join(__dirname,'serve.py'),'--port','3104','--real',process.env.TEST_REAL||'inventory,stats,machine'],{cwd:root,windowsHide:true,stdio:'ignore'});for(let i=0;i<50;i++){try{if((await fetch('http://127.0.0.1:3104/api/config')).ok)return;}catch{}await sleep(100);}throw Error('server start timeout');}
async function stop(){if(!server||server.exitCode!==null)return;await new Promise(r=>{server.once('exit',r);server.kill()});}
async function run(id,fn){try{results.push({id,status:'通过',detail:await fn()})}catch(e){results.push({id,status:'不通过',detail:String(e)})}}
async function place(page){await page.goto('http://127.0.0.1:3104');await page.locator('#base-options button').filter({hasText:'茉莉绿茶'}).click();await page.locator('#primary:enabled').waitFor();await page.locator('#primary').click();await page.locator('#screen-pay').waitFor();}
(async()=>{await start();browser=await chromium.launch({headless:true,channel:'msedge'});const c=await browser.newContext({viewport:{width:800,height:1280}});const p=await c.newPage();p.on('pageerror',e=>errors.push(String(e)));
try{
 await run('T4-delayed-create-response',async()=>{let order;await p.route('**/api/orders',async route=>{const r=await route.fetch();order=await r.json();await sleep(3500);await route.fulfill({response:r})});await place(p);const displayed=Number(await p.locator('#countdown-sec').textContent());const real=Math.ceil((order.expires_at-Date.now())/1000);await p.screenshot({path:path.join(dest,'T4-delayed-response.png')});await p.unroute('**/api/orders');await p.locator('#pay-cancel').click();if(Math.abs(displayed-real)>2)throw Error(JSON.stringify({displayed,remaining_server_seconds:real}));return {displayed,real};});
 await run('F8-service-restart',async()=>{await place(p);await stop();await sleep(1500);await start();await sleep(2500);const note=await p.locator('#pay-note').textContent();await p.screenshot({path:path.join(dest,'F8-service-restart.png')});if(await p.locator('#screen-pay').isVisible()&&note.includes('网络异常'))throw Error(note);return note;});
}finally{await c.close();await browser.close();await stop();fs.writeFileSync(path.join(dest,'browser-reliability.json'),JSON.stringify({results,errors},null,2));console.log(JSON.stringify({results,errors}));}})().catch(async e=>{console.error(e);await stop();if(browser)await browser.close();process.exitCode=1});
