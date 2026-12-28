import sys,os,json,time
sys.path.insert(0,os.path.join(os.getcwd(),'tools'))
from get_muse_cookie import WS, wait_cdp
ws=WS(wait_cdp(9444,10))
ck=ws.call('Storage.getCookies',{}).get('cookies',[])
now=time.time()
print(f"{'name':32}{'expires_raw':>16}{'剩余天':>10}   httpOnly")
for c in sorted(ck,key=lambda x:x.get('name') or ''):
    d=(c.get('domain') or '').lstrip('.')
    if 'muse.ai' not in d: continue
    e=c.get('expires',-1)
    days=(e-now)/86400 if e>0 else -1
    print(f"{c['name']:32}{e:>16.0f}{(f'{days:.2f}' if days>0 else 'session'):>10}   {c.get('httpOnly')}")
