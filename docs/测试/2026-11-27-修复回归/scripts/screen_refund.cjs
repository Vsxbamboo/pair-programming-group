// /screen at the user's window size + refund dialog flow (own local test server only).
const {chromium}=require(process.env.PLAYWRIGHT_MODULE);
const B='http://127.0.0.1:3101';const OUT=process.env.OUT_DIR;const path=require('path');
const sleep=ms=>new Promise(r=>setTimeout(r,ms));const res={screen:{},refund:{}};const errors=[];
const measure=f=>f.evaluate(()=>{const se=document.scrollingElement;const inner=[...document.querySelectorAll('*')].filter(e=>{const s=getComputedStyle(e);return /(auto|scroll)/.test(s.overflowY)&&e.scrollHeight>e.clientHeight+1&&e.offsetParent!==null}).map(e=>(e.id||e.className)+':'+(e.scrollHeight-e.clientHeight));
 return {vw:innerWidth,vh:innerHeight,page_overflow:Math.max(0,se.scrollHeight-innerHeight),inner};});
(async()=>{const b=await chromium.launch({headless:true,channel:'msedge'});
try{
 // A. window content area on a 1440x810 work area: ~ 490x770
 for(const [w,h] of [[496,770],[1440,770]]){const c=await b.newContext({viewport:{width:w,height:h}});const p=await c.newPage();p.on('pageerror',e=>errors.push(String(e)));
  await p.goto(B+'/screen');const f=p.frameLocator('#machine');const fr=p.frame({url:/127\.0\.0\.1:3101\/$/})||p.frames()[1];
  await f.locator('#base-options button').first().waitFor();await sleep(300);const r={menu:await measure(fr)};
  await f.locator('#base-options button').filter({hasText:'经典奶茶'}).click();await f.locator('#primary:enabled').waitFor();
  for(const t of ['大杯','黑糖珍珠','香滑布丁']){const btn=f.locator('button.opt').filter({hasText:t}).first();if(await btn.count())await btn.click();}
  await sleep(300);r.custom=await measure(fr);
  await f.locator('#primary').click();await f.locator('#pay-cancel').waitFor();await sleep(300);r.pay=await measure(fr);
  const box=await p.locator('#machine').boundingBox();const cb=await f.locator('#pay-cancel').boundingBox();
  r.cancel_inside_frame=cb.y>=box.y&&cb.y+cb.height<=box.y+box.height+1;r.frame_box={w:Math.round(box.width),h:Math.round(box.height)};
  await p.screenshot({path:path.join(OUT,`screen-pay-${w}x${h}.png`)});
  await f.locator('#pay-cancel').click();await f.locator('#screen-result').waitFor();r.result=await measure(fr);
  res.screen[`${w}x${h}`]=r;await c.close();}
 // B. refund dialog
 const c=await b.newContext({viewport:{width:1440,height:770}});const req=c.request;const p=await c.newPage();p.on('pageerror',e=>errors.push(String(e)));
 const o=await(await req.post(B+'/api/orders',{data:{base_id:'jasmine'}})).json();await req.post(`${B}/api/dev/payments/${o.order_id}/succeed`);
 await req.get(`${B}/api/orders/${o.order_id}`);await req.post(B+'/api/dev/machine/faults',{data:{code:'CUP_JAM'}});
 const failed=await(await req.get(`${B}/api/orders/${o.order_id}`)).json();res.refund.order_status=failed.status;
 await p.goto(B+'/admin');await p.locator('#failed-orders button').first().waitFor();
 await p.locator('#failed-orders button').first().click();res.refund.without_operator=await p.locator('#refund-msg').textContent();
 res.refund.dialog_open_without_operator=await p.locator('#refund-dialog').evaluate(d=>d.open);
 await p.locator('#operator').fill('小王');await p.locator('#failed-orders button').first().click();
 res.refund.dialog_open=await p.locator('#refund-dialog').evaluate(d=>d.open);
 res.refund.fields={order:await p.locator('#rd-order').textContent(),recipe:await p.locator('#rd-recipe').textContent(),reason:await p.locator('#rd-reason').textContent(),operator:await p.locator('#rd-operator').textContent(),amount:await p.locator('#rd-amount').textContent()};
 res.refund.focus=await p.evaluate(()=>document.activeElement.id);await p.screenshot({path:path.join(OUT,'refund-dialog.png')});
 await p.keyboard.press('Escape');await sleep(200);res.refund.closed_by_esc=!(await p.locator('#refund-dialog').evaluate(d=>d.open));
 res.refund.still_failed_after_cancel=(await(await req.get(`${B}/api/orders/${o.order_id}`)).json()).status;
 let posts=0;p.on('request',r=>{if(r.url().includes('/refund')&&r.method()==='POST')posts++;});
 await p.route('**/refund',async route=>{await sleep(800);await route.continue();});
 await p.locator('#failed-orders button').first().click();await p.locator('#rd-confirm').click();
 res.refund.busy_text=await p.locator('#rd-confirm').textContent();res.refund.busy_disabled=await p.locator('#rd-confirm').isDisabled();
 await p.locator('#rd-confirm').click({force:true}).catch(()=>{});
 await p.locator('#refund-dialog').waitFor({state:'hidden',timeout:5000});await sleep(300);
 res.refund.posts=posts;res.refund.msg=await p.locator('#refund-msg').textContent();
 res.refund.final_status=(await(await req.get(`${B}/api/orders/${o.order_id}`)).json()).status;
 res.refund.list_after=await p.locator('#failed-orders').textContent();
 await req.post(B+'/api/admin/machine/clear-fault',{data:{}});await c.close();
}catch(e){res.error=String(e)}finally{await b.close();res.pageerrors=errors;console.log(JSON.stringify(res,null,1));}})();
