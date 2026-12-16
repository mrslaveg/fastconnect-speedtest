#!/usr/bin/env python3
import argparse, csv, getpass, json, os, secrets, shutil, statistics, subprocess, tempfile, time, urllib.request, urllib.parse
import yaml

p=argparse.ArgumentParser(description='Sequential Mihomo node benchmark')
p.add_argument('--mihomo', default='mihomo'); p.add_argument('--rounds',type=int,default=3)
p.add_argument('--download-mb',type=int,default=10); p.add_argument('--upload-mb',type=int,default=20)
p.add_argument('--output',default='fastconnect-speedtest.csv'); p.add_argument('--proxy-port',type=int,default=17890); p.add_argument('--api-port',type=int,default=19090)
a=p.parse_args()
if min(a.rounds,a.download_mb,a.upload_mb)<1: p.error('positive test sizes and rounds required')
url=getpass.getpass('Subscription URL (hidden): ')
# Disable inherited proxy settings for the control plane and subscription fetch.
env={k:v for k,v in os.environ.items() if k.lower() not in ('http_proxy','https_proxy','all_proxy','no_proxy')}
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
secret=secrets.token_hex(24); group='FC-BENCH-'+secret[:8]; base=f'http://127.0.0.1:{a.api_port}'
def api(path, data=None):
    req=urllib.request.Request(base+path, data=None if data is None else json.dumps(data).encode(),headers={'Authorization':'Bearer '+secret,'Content-Type':'application/json'},method='GET' if data is None else 'PUT')
    with opener.open(req,timeout=10) as r: return json.loads(r.read() or b'null')
def bench(proxy, upload, payload):
    target='https://speed.cloudflare.com/__up' if upload else f'https://speed.cloudflare.com/__down?bytes={a.download_mb*1000000}&nonce={secrets.token_hex(6)}'
    cmd=['curl','-q','--silent','--show-error','--fail','--connect-timeout','5','--max-time','15','--output',os.devnull,'--write-out','%{http_code} %{size_download} %{size_upload} %{speed_download} %{speed_upload} %{time_starttransfer}']
    if proxy: cmd+=['--proxy',f'socks5h://127.0.0.1:{a.proxy_port}','--noproxy','']
    else: cmd+=['--noproxy','*']
    if upload: cmd+=['--header','Content-Type: application/octet-stream','--data-binary','@'+payload]
    r=subprocess.run(cmd+[target],capture_output=True,text=True,env=env)
    try:
        code,down,up,sd,su,tt=map(float,r.stdout.split()); expected=(a.upload_mb if upload else a.download_mb)*1000000
        actual=up if upload else down
        if r.returncode or not 200<=code<300 or actual < (expected if upload else min(expected,1000000)):
            return None,None,f'curl={r.returncode}, HTTP={int(code)}, bytes={int(actual)}: {r.stderr.strip()}'
        if not upload and actual != expected:
            print(f' [received {actual/1e6:.2f} MB of {expected/1e6:.2f} MB]',end='',flush=True)
        return (su if upload else sd)*8/1e6,tt*1000,''
    except ValueError: return None,None,'invalid curl output'
def med(x): return round(statistics.median(x),2) if x else None
with tempfile.TemporaryDirectory(prefix='fc-bench-') as d:
    req=urllib.request.Request(url,headers={'User-Agent':'SSClash'})
    with opener.open(req,timeout=30) as r: config=yaml.safe_load(r.read())
    if not isinstance(config,dict) or not isinstance(config.get('proxies'),list) or not config['proxies']:
        raise SystemExit('Expected full Mihomo YAML with inline proxies; provider-only and URI subscriptions are not supported.')
    proxies=config['proxies']; names=[x['name'] for x in proxies if x.get('type') not in ('direct','reject','pass','compatible')]
    if not names or len(set(names))!=len(names): raise SystemExit('No usable nodes or duplicate names')
    # Preserve node definitions, but deliberately discard subscription routing and listeners.
    cfg={'mixed-port':a.proxy_port,'allow-lan':False,'bind-address':'127.0.0.1','mode':'rule','log-level':'warning','external-controller':f'127.0.0.1:{a.api_port}','secret':secret,'ipv6':False,'proxies':proxies,'proxy-groups':[{'name':group,'type':'select','proxies':names}],'rules':['MATCH,'+group]}
    path=os.path.join(d,'config.yaml'); payload=os.path.join(d,'upload.bin')
    with open(path,'w') as f: yaml.safe_dump(cfg,f,allow_unicode=True)
    with open(payload,'wb') as f: f.write(os.urandom(a.upload_mb*1000000))
    with open(os.path.join(d,'mihomo.log'),'w+') as log:
        proc=subprocess.Popen([a.mihomo,'-d',d,'-f',path],stdout=log,stderr=log,env=env)
        try:
            for i in range(60):
                if proc.poll() is not None: raise RuntimeError('Mihomo exited; check binary, config and free ports')
                try: api('/version'); break
                except Exception: time.sleep(.5)
            else: raise RuntimeError('Mihomo API not ready')
            rows=[]
            def save():
                dm=med([r['download_mbps'] for r in rows[1:] if r['down_ok']==a.rounds]); um=med([r['upload_mbps'] for r in rows[1:] if r['up_ok']==a.rounds])
                for r in rows:
                    for key,m in [('download',dm),('upload',um)]:
                        v=r[key+'_mbps']; r[key+'_pct_median']=round(v/m*100,1) if v is not None and m else None
                if rows:
                    with open(a.output+'.tmp','w',newline='',encoding='utf-8-sig') as f:
                        w=csv.DictWriter(f,fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
                    os.replace(a.output+'.tmp',a.output)
                return dm,um
            for name in ['DIRECT baseline']+names:
                print(f'\n[{len(rows)+1}/{len(names)+1}] {name}',flush=True)
                proxy=name!='DIRECT baseline'
                if proxy:
                    api('/proxies/'+urllib.parse.quote(group,safe=''),{'name':name})
                    if api('/proxies/'+urllib.parse.quote(group,safe='')).get('now')!=name: raise RuntimeError('Node selection failed')
                ds=[]; us=[]; ts=[]; errors=[]
                for i in range(a.rounds):
                    for upload,values in [(False,ds),(True,us)]:
                        print(f'  {i+1}/{a.rounds} '+('UP' if upload else 'DOWN')+' ...',end='',flush=True)
                        v,t,e=bench(proxy,upload,payload)
                        print(f' {v:.2f} Mbps' if v is not None else f' ERROR: {e}',flush=True)
                        if e: errors.append(('up' if upload else 'down')+': '+e)
                        else:
                            values.append(v)
                            if not upload: ts.append(t)
                row={'node':name,'download_mbps':med(ds),'upload_mbps':med(us),'down_ok':len(ds),'up_ok':len(us),'errors':'; '.join(errors)}; rows.append(row)
                print(f"{name}: down={row['download_mbps']} up={row['upload_mbps']} Mbps (DOWN {len(ds)}/{a.rounds}, UP {len(us)}/{a.rounds})",flush=True)
                save()
            dm,um=save()
            print('Fleet median DOWN/UP:',dm,um,'Mbps')
            print('Saved:',a.output)
        except KeyboardInterrupt:
            print('\nInterrupted. Completed nodes saved to',a.output)
        finally:
            proc.terminate()
            try: proc.wait(timeout=5)
            except subprocess.TimeoutExpired: proc.kill(); proc.wait()
