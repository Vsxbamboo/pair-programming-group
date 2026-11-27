// Which kiosk screens need scrolling at which window sizes (measurement only).
const {chromium}=require(process.env.PLAYWRIGHT_MODULE);
const B='http://127.0.0.1:3101';const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const measure=p=>p.evaluate(()=>{const se=document.scrollingElement;const inner=[...document.querySelectorAll('*')].filter(e=>{const s=getComputedStyle(e);return /(auto|scroll)/.test(s.overflowY)&&e.scrollHeight>e.clientHeight+1&&e.offsetParent!==null}).map(e=>(e.id||e.className||e.tagName)+':'+(e.scrollHeight-e.clientHeight));
 return {page_overflow_px:Math.max(0,se.scrollHeight-innerHeight),inner};});
(async()=>{const b=await chromium.launch({headless:true,channel:'msedge'});const res={};
for(const [w,h] of [[800,1280],[1080,1920],[1280,800],[1280,720],[600,960]]){const c=await b.newContext({viewport:{width:w,height:h}});const p=await c.newPage();const r={};
 try{await p.goto(B);await p.locator('#base-options button').first().waitFor();await sleep(300);r.menu=await measure(p);
  await p.locator('#base-options button').filter({hasText:'经典奶茶'}).click();await p.locator('#primary:enabled').waitFor();await sleep(300);r.custom=await measure(p);
  await p.locator('#primary').click();await p.locator('#pay-cancel').waitFor();await sleep(300);r.pay=await measure(p);
  await p.locator('#pay-cancel').click();await p.locator('#screen-result').waitFor();await sleep(300);r.result=await measure(p);
 }catch(e){r.error=String(e)}res[`${w}x${h}`]=r;await c.close();}
await b.close();console.log(JSON.stringify(res));})();
