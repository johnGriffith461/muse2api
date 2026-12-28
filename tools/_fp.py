import sys,os,json,time
sys.path.insert(0,os.path.join(os.getcwd(),'tools'))
from get_muse_cookie import WS, wait_cdp
from import_accounts import Page
ws=WS(wait_cdp(9444,10))
tid=[t for t in ws.call('Target.getTargets',{})['targetInfos'] if t['type']=='page'][0]['targetId']
p=Page(ws,target_id=tid)
p.ev("window.__fpProbe=1")
print(json.dumps(p.ev("""JSON.stringify({
 ua: navigator.userAgent,
 lang: navigator.language,
 langs: navigator.languages,
 tz: Intl.DateTimeFormat().resolvedOptions().timeZone,
 offset: new Date().getTimezoneOffset(),
 platform: navigator.platform,
 hc: navigator.hardwareConcurrency,
 dm: navigator.deviceMemory,
 webdriver: navigator.webdriver,
 plugins: navigator.plugins.length,
 screen: [screen.width,screen.height,screen.availWidth,screen.availHeight],
 dpr: devicePixelRatio,
 canvasHash: (()=>{const c=document.createElement('canvas');const x=c.getContext('2d');x.textBaseline='top';x.font='14px Arial';x.fillText('muse-fp',2,2);return c.toDataURL().slice(-48);})(),
 webglVendor: (()=>{const c=document.createElement('canvas');const g=c.getContext('webgl');const d=g&&g.getExtension('WEBGL_debug_renderer_info');return d?[g.getParameter(d.UNMASKED_VENDOR_WEBGL),g.getParameter(d.UNMASKED_RENDERER_WEBGL)]:null;})(),
 fonts: (()=>{const b=['Microsoft YaHei','SimSun','Segoe UI','Arial','Helvetica'];const s=document.createElement('span');s.style.fontSize='72px';s.textContent='mmmmmmmmmmlli';document.body.appendChild(s);const r={};for(const f of b){s.style.fontFamily=f;r[f]=s.offsetWidth;}document.body.removeChild(s);return r;})()
})"""),ensure_ascii=False,indent=1))
ws.close()
