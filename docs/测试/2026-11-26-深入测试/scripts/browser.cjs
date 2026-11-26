// npm install playwright; PLAYWRIGHT_MODULE may point to a private installed copy.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const fs=require('fs');const path=require('path');
const dest=path.resolve(__dirname,'..');const results=[];const errors=[];let browser;
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function check(id,fn){if(id.startsWith('D2-')){results.push({id,status:'跳过',detail:'用户要求不开展安全专项测试'});return;}try{const detail=await fn();results.push({id,status:'通过',detail});}catch(e){results.push({id,status:'不通过',error:String(e)});}fs.writeFileSync(path.join(dest,'browser-results.json'),JSON.stringify({results,errors},null,2));}
const assert=(x,msg)=>{if(!x)throw Error(msg)};
async function context(size={width:800,height:1280}){const c=await browser.newContext({viewport:size});c.on('page',p=>{p.on('pageerror',e=>errors.push({type:'pageerror',error:String(e)}));p.on('console',m=>{if(m.type()==='error')errors.push({type:'console',text:m.text()});});});return c;}
async function home(p,port=3101){await p.goto(`http://127.0.0.1:${port}`);await p.locator('#base-options button').first().waitFor();}
async function custom(p){await p.locator('#base-options button').filter({hasText:'茉莉绿茶'}).click();await p.locator('#primary:enabled').waitFor();}
async function order(p){await custom(p);const response=p.waitForResponse(r=>r.url().endsWith('/api/orders')&&r.request().method()==='POST');await p.locator('#primary').click();const o=await(await response).json();await p.locator('#pay-cancel').waitFor();return o;}
async function snap(p,name){await p.screenshot({path:path.join(dest,name+'.png'),fullPage:false});}
(async()=>{browser=await chromium.launch({headless:true,channel:'msedge'});
try{
 for(const delay of [30,120,400])for(let n=0;n<3;n++)await check(`B2-${delay}-${n}`,async()=>{
  const c=await context();const p=await c.newPage();await home(p);await custom(p);let posts=0;p.on('request',r=>{if(r.url().endsWith('/api/orders')&&r.method()==='POST')posts++});
  const box=await p.locator('#primary').boundingBox();await p.mouse.click(box.x+box.width/2,box.y+box.height/2);await sleep(delay);await p.mouse.click(box.x+box.width/2,box.y+box.height/2);await sleep(500);
  const rows=await(await c.request.get('http://127.0.0.1:3101/api/admin/orders')).json();const active=rows.filter(o=>o.status==='AWAITING_PAYMENT');
  assert(posts===1&&active.length===1&&await p.locator('#screen-pay').isVisible(),JSON.stringify({posts,active:active.length}));
  await snap(p,`B2-${delay}-${n}`);await p.locator('#pay-cancel').click();await c.close();return {posts,active:active.length};
 });
 for(const [width,height] of [[800,1280],[1080,1920],[1280,800]])await check(`B3-${width}x${height}`,async()=>{
  const c=await context({width,height});try{const p=await c.newPage();await home(p);await order(p);
  const b=await p.locator('#pay-cancel').boundingBox();await snap(p,`B3-${width}x${height}`);assert(b.y>=0&&b.y+b.height<=height,JSON.stringify(b));
  await p.locator('#pay-cancel').click();await p.locator('#result-title').filter({hasText:'已取消'}).waitFor();return b;}finally{await c.close();}
 });
 await check('B4-low-milk',async()=>{const c=await context();try{const p=await c.newPage();await home(p,3102);
  const buttons=await p.locator('#base-options button').evaluateAll(bs=>bs.map(b=>({text:b.textContent,disabled:b.disabled})));
  for(const text of ['经典奶茶','醇香拿铁'])assert(buttons.find(b=>b.text.includes(text)).disabled,text);
  assert(!buttons.find(b=>b.text.includes('茉莉绿茶')).disabled,'jasmine');await snap(p,'B4-low-milk');return buttons;}finally{await c.close();}});
 await check('S1-two-tabs',async()=>{const c=await context();try{const a=await c.newPage(),b=await c.newPage();await home(a);await order(a);await home(b);await order(b);await a.locator('#result-title').filter({hasText:'已取消'}).waitFor();await snap(a,'S1-cancelled-old-tab');await b.locator('#pay-cancel').click();}finally{await c.close();}});
 await check('T4-clock-drift',async()=>{const c=await context();try{const p=await c.newPage();await p.clock.install();await home(p);const o=await order(p);const initial=Number(await p.locator('#countdown-sec').textContent());await p.clock.setSystemTime(new Date(Date.now()+60000));await p.clock.runFor(500);const fast=Number(await p.locator('#countdown-sec').textContent());await snap(p,'T4-fast-clock');
  await p.clock.setSystemTime(new Date(Date.now()-60000));await p.clock.runFor(500);const slow=Number(await p.locator('#countdown-sec').textContent());await snap(p,'T4-slow-clock');await p.locator('#pay-cancel').click();assert(Math.abs(initial-fast)<=2&&Math.abs(initial-slow)<=2,JSON.stringify({initial,fast,slow,expires_at:o.expires_at}));}finally{await c.close();}});
 for(const view of ['menu','custom','paying','done','cancelled','failed'])await check('T5-'+view,async()=>{
  const c=await context();try{const p=await c.newPage();await p.clock.install();await home(p);
   if(view==='custom')await custom(p);
   if(['paying','done','cancelled','failed'].includes(view)){const o=await order(p);
    if(view==='cancelled')await p.locator('#pay-cancel').click();
    if(['done','failed'].includes(view)){await c.request.post(`http://127.0.0.1:3101/api/dev/payments/${o.order_id}/succeed`);
     if(view==='failed')await c.request.post('http://127.0.0.1:3101/api/dev/machine/faults',{data:{code:'CUP_JAM'}});
     else await sleep(6500);
     await p.clock.runFor(1500);await sleep(150);await p.locator('#screen-result').waitFor();
    }
   }
   await p.clock.fastForward(91000);await sleep(200);const visible=await p.locator('section.view:visible').getAttribute('id');await snap(p,'T5-'+view);
   if(view==='paying'){assert(visible==='screen-pay',visible);await p.locator('#pay-cancel').click();}else assert(visible==='screen-menu',visible);
   return {visible,browser_time_advanced_ms:91000};
  }finally{await c.request.post('http://127.0.0.1:3101/api/admin/machine/clear-fault',{data:{}});await c.close();}
 });
 await check('D2-XSS-restock',async()=>{const c=await context();try{const p=await c.newPage();let dialogs=0;p.on('dialog',async d=>{dialogs++;await d.dismiss()});await p.goto('http://127.0.0.1:3101/admin');await p.locator('#material option').first().waitFor({state:'attached'});
  const payload='<img src=x onerror=alert(1)>';await p.locator('#operator').fill(payload);await p.locator('#material').selectOption('coconut');await p.locator('#qty').fill('1');await p.locator('#restock-form button[type=submit]').click();await p.locator('#restocks').filter({hasText:payload}).waitFor();assert(dialogs===0&&await p.locator('#restocks img').count()===0,'HTML executed');await snap(p,'D2-safe-text');}finally{await c.close();}});
 await check('D10-no-demo-ui',async()=>{const c=await context();try{const p=await c.newPage();await home(p,3103);await order(p);assert(!await p.locator('#demo-pay').isVisible(),'demo payment visible');await p.goto('http://127.0.0.1:3103/admin');await sleep(500);assert(!await p.locator('#demo-box').isVisible(),'fault buttons visible');await snap(p,'D10-no-demo');}finally{await c.close();}});
 await check('F8-network-offline-recover',async()=>{const c=await context();try{const p=await c.newPage();await home(p);await order(p);await c.setOffline(true);await sleep(1500);await snap(p,'F8-offline');const text=await p.locator('#pay-note').textContent();await c.setOffline(false);await sleep(1500);assert(await p.locator('#screen-pay').isVisible(),'payment page lost');await p.locator('#pay-cancel').click();return {offline_message:text};}finally{await c.close();}});
 await check('F8-api-error',async()=>{const c=await context();try{const p=await c.newPage();await home(p);await custom(p);await p.route('**/api/orders',r=>r.fulfill({status:502,contentType:'application/json',body:JSON.stringify({error:{code:'PAYMENT_ERROR',message:'测试：支付暂时不可用'}})}));await p.locator('#primary').click();await p.locator('#bar-message').filter({hasText:'支付暂时不可用'}).waitFor();await snap(p,'F8-api-error');}finally{await c.close();}});
}finally{await browser.close();fs.writeFileSync(path.join(dest,'browser-results.json'),JSON.stringify({results,errors},null,2));console.log(JSON.stringify({cases:results.length,failed:results.filter(x=>x.status!=='通过'),pageerrors:errors.filter(x=>x.type==='pageerror')}));}})().catch(e=>{console.error(e);process.exitCode=1});
