// Real-time (no fake clock) check of result-page dwell times and fault-during-making screen.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE);
const B='http://127.0.0.1:3105';const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const out={};
async function visible(p){return p.locator('section.view:visible').getAttribute('id');}
async function order(p){await p.goto(B);await p.locator('#base-options button').filter({hasText:'茉莉绿茶'}).click();await p.locator('#primary:enabled').waitFor();
 const r=p.waitForResponse(x=>x.url().endsWith('/api/orders')&&x.request().method()==='POST');await p.locator('#primary').click();const o=await(await r).json();await p.locator('#pay-cancel').waitFor();return o;}
async function dwell(p,label){const t0=Date.now();await p.locator('#screen-menu').waitFor({state:'visible',timeout:90000});return Math.round((Date.now()-t0)/100)/10;}
(async()=>{const b=await chromium.launch({headless:true,channel:'msedge'});const c=await b.newContext({viewport:{width:800,height:1280}});const p=await c.newPage();
try{
 // A. timeout (server timeout 10 s here)
 await order(p);await p.locator('#screen-result').waitFor({timeout:30000});
 out.timeout={title:await p.locator('#result-title').textContent(),seconds_on_result:await dwell(p)};
 // B. cancel
 await order(p);await p.locator('#pay-cancel').click();await p.locator('#screen-result').waitFor();
 out.cancel={title:await p.locator('#result-title').textContent(),seconds_on_result:await dwell(p)};
 // C. fault while making
 const o=await order(p);await c.request.post(`${B}/api/dev/payments/${o.order_id}/succeed`);await p.locator('#screen-making').waitFor();await sleep(1500);
 await c.request.post(`${B}/api/dev/machine/faults`,{data:{code:'CUP_JAM'}});await sleep(2500);
 out.fault={screen:await visible(p),paused_overlay:await p.locator('#paused').isVisible(),title:await p.locator('#result-title').textContent(),order_no:await p.locator('#result-order').textContent()};
 out.fault.seconds_on_result=await dwell(p);out.fault.paused_after_return=await p.locator('#paused').isVisible();
}catch(e){out.error=String(e);}finally{await b.close();console.log(JSON.stringify(out,null,1));}})();
