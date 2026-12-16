#!/usr/bin/env python3
"""FastConnect SpeedTest v0.3 development candidate."""
import argparse
import csv
import getpass
import json
import os
import pathlib
import re
import secrets
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

VERSION = "0.3"
CLEAN_ENV = {k:v for k,v in os.environ.items() if k.lower() not in ("http_proxy","https_proxy","all_proxy","no_proxy")}
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
DEFAULTS = dict(rounds=3, download_mb=10, upload_mb=20, timeout=15)
HOST = re.sub(r"[^a-zA-Z0-9._-]", "_", socket.gethostname())
FIELDS = ["node","download_mbps","upload_mbps","down_ok","up_ok","errors","download_pct_median","upload_pct_median"]

def terminal(s):
    return "".join(c if c.isprintable() else "?" for c in str(s))

def color(s, n=33):
    return f"\033[{n}m{s}\033[0m" if sys.stdout.isatty() and not os.getenv("NO_COLOR") else s

def positive(s):
    n = int(s)
    if n < 1:
        raise argparse.ArgumentTypeError("значение должно быть положительным")
    return n

def port(s):
    n = positive(s)
    if n > 65535:
        raise argparse.ArgumentTypeError("недопустимый порт")
    return n

def med(values):
    return round(statistics.median(values),2) if values else None

def atomic_csv(path, rows, fields):
    path = pathlib.Path(path)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8-sig", newline="", dir=path.parent, delete=False) as f:
        temp = f.name
        try:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)
            f.flush()
            os.fsync(f.fileno())
            os.replace(temp, path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)

def report_path():
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    return pathlib.Path(f"fastconnect-speedtest_{HOST}_{stamp}.csv")

def display(rows):
    print("\n" + color("РЕЗУЛЬТАТЫ (Мбит/с)"))
    print(f"{'Нода':30} {'Загрузка':>10} {'Отдача':>10} {'Успешно':>10}")
    for r in sorted(rows,key=lambda x:(x["node"]!="DIRECT baseline", -(x["download_mbps"] or 0))):
        d = "-" if r["download_mbps"] is None else f'{r["download_mbps"]:.2f}'
        u = "-" if r["upload_mbps"] is None else f'{r["upload_mbps"]:.2f}'
        print(f'{terminal("DIRECT (без прокси)" if r["node"]=="DIRECT baseline" else r["node"])[:30]:30} {d:>10} {u:>10} {r["down_ok"]:>4}/{r["up_ok"]:<4}')

def load_nodes():
    import yaml
    if not sys.stdin.isatty():
        raise RuntimeError("Для скрытого ввода подписки нужен интерактивный терминал")
    url = getpass.getpass("Ссылка подписки (скрытый ввод): ")
    if urllib.parse.urlsplit(url).scheme not in ("https","http"):
        raise ValueError("Требуется подписка HTTP(S)")
    req = urllib.request.Request(url,headers={"User-Agent":"SSClash"})
    with OPENER.open(req,timeout=30) as r:
        raw = r.read(16*1024*1024+1)
    if len(raw)>16*1024*1024:
        raise ValueError("Слишком большая подписка")
    config = yaml.safe_load(raw)
    if not isinstance(config,dict) or not isinstance(config.get("proxies"),list):
        raise ValueError("Требуется полный YAML Mihomo со списком proxies")
    proxies = [x for x in config["proxies"] if isinstance(x,dict) and isinstance(x.get("name"),str) and x.get("type") not in ("direct","reject","pass","compatible")]
    names = [x["name"] for x in proxies]
    if not names or len(set(names)) != len(names) or "DIRECT baseline" in names:
        raise ValueError("Нет подходящих нод либо есть повторяющиеся или зарезервированные имена")
    return proxies

def get_mihomo(a):
    if a.mihomo:
        return a.mihomo
    helper = pathlib.Path(__file__).with_name("mihomo.sh")
    if not helper.is_file():
        if shutil.which("mihomo"):
            return shutil.which("mihomo")
        raise RuntimeError("Mihomo не найден; используйте run.sh или --mihomo")
    target = helper.with_name("mihomo")
    if not target.is_file():
        subprocess.run(["bash",str(helper),str(target)],check=True)
    return str(target)

def error_type(error, upload=False):
    if not error:
        return ""
    if "curl=28" in error:
        return "timeout_with_interim_http_response" if upload and "HTTP=100" in error else "timeout"
    if "curl=56" in error:
        return "receive_or_connection_error"
    return "transfer_or_http_error"

def bench(a, proxy, upload, payload):
    target='https://speed.cloudflare.com/__up' if upload else f'https://speed.cloudflare.com/__down?bytes={a.download_mb*1000000}&nonce={secrets.token_hex(6)}'
    cmd=['curl','-q','--silent','--show-error','--fail','--connect-timeout','5','--max-time',str(a.timeout),'--output',os.devnull,'--write-out','%{http_code} %{size_download} %{size_upload} %{speed_download} %{speed_upload} %{time_starttransfer}']
    if proxy: cmd+=['--proxy',f'socks5h://127.0.0.1:{a.proxy_port}','--noproxy','']
    else: cmd+=['--noproxy','*']
    if upload: cmd+=['--header','Content-Type: application/octet-stream','--data-binary','@'+payload]
    r=subprocess.run(cmd+[target],capture_output=True,text=True,env=CLEAN_ENV)
    try:
        code,down,up,sd,su,tt=map(float,r.stdout.split()); expected=(a.upload_mb if upload else a.download_mb)*1000000
        actual=up if upload else down
        if r.returncode or not 200<=code<300 or actual < (expected if upload else min(expected,1000000)):
            return None,None,f'curl={r.returncode}, HTTP={int(code)}, bytes={int(actual)}: {r.stderr.strip()}'
        if not upload and actual != expected:
            print(f' [получено {actual/1e6:.2f} МБ из {expected/1e6:.2f} МБ]',end='',flush=True)
        return (su if upload else sd)*8/1e6,tt*1000,''
    except ValueError: return None,None,'invalid curl output'

def benchmark(a, proxies=None, selected=None):
    if not shutil.which("curl"):
        raise RuntimeError("Требуется curl")
    if a.proxy_port == a.api_port and proxies:
        raise ValueError("Порты прокси и API должны различаться")
    names = [] if proxies is None else [x["name"] for x in proxies if selected is None or x["name"] in selected]
    if proxies is not None and not names:
        raise ValueError("Нет подходящих нод")
    names = (["DIRECT baseline"] if not a.no_baseline or proxies is None else []) + names
    path = pathlib.Path(a.output) if a.output else report_path()
    detail_path = path.with_name(path.stem+"_measurements.csv")
    if path == detail_path:
        raise ValueError("Некорректный путь отчёта")
    rows, details = [], []
    def save():
        fleet = [r for r in rows if r["node"]!="DIRECT baseline"]
        for key, ok in [("download","down_ok"),("upload","up_ok")]:
            m = med([r[key+"_mbps"] for r in fleet if r[ok]==a.rounds])
            for r in rows:
                v = r[key+"_mbps"]
                r[key+"_pct_median"] = round(v/m*100,1) if v is not None and m else None
        if rows:
            atomic_csv(path,rows,FIELDS)
        if details:
            atomic_csv(detail_path,details,["node","round","direction","mbps","ttfb_ms","error_type","error"])
    with tempfile.TemporaryDirectory(prefix="fc-bench-") as directory:
        d=pathlib.Path(directory)
        payload=d/"upload.bin"
        with payload.open("wb") as f:
            remaining=a.upload_mb*1000000
            while remaining:
                n=min(remaining,1024*1024)
                f.write(os.urandom(n))
                remaining-=n
        proc=None
        log=None
        try:
            if proxies is not None:
                import yaml
                for port_number in (a.proxy_port,a.api_port):
                    with socket.socket() as sock:
                        sock.bind(("127.0.0.1",port_number))
                secret=secrets.token_hex(24)
                group="FC-BENCH-"+secret[:8]
                def api(path, data=None):
                    req=urllib.request.Request(f"http://127.0.0.1:{a.api_port}"+path,data=None if data is None else json.dumps(data).encode(),headers={"Authorization":"Bearer "+secret,"Content-Type":"application/json"},method="GET" if data is None else "PUT")
                    with OPENER.open(req,timeout=10) as r:
                        return json.loads(r.read() or b"null")
                cfg={"mixed-port":a.proxy_port,"allow-lan":False,"bind-address":"127.0.0.1","mode":"rule","log-level":"warning","external-controller":f"127.0.0.1:{a.api_port}","secret":secret,"ipv6":False,"proxies":proxies,"proxy-groups":[{"name":group,"type":"select","proxies":[n for n in names if n!="DIRECT baseline"]}],"rules":["MATCH,"+group]}
                (d/"config.yaml").write_text(yaml.safe_dump(cfg,allow_unicode=True))
                log=(d/"mihomo.log").open("w+")
                proc=subprocess.Popen([get_mihomo(a),"-d",str(d),"-f",str(d/"config.yaml")],stdout=log,stderr=log,env=CLEAN_ENV)
                for _ in range(60):
                    if proc.poll() is not None:
                        raise RuntimeError("Mihomo завершился; проверьте конфигурацию и порты")
                    try:
                        api("/version")
                        break
                    except Exception:
                        time.sleep(.5)
                else:
                    raise RuntimeError("API Mihomo не готов")
            for idx,name in enumerate(names,1):
                label_name = "DIRECT (без явного прокси)" if name=="DIRECT baseline" else terminal(name)
                print(f"\n[{idx}/{len(names)}] {label_name}",flush=True)
                proxy=name!="DIRECT baseline"
                if proxy:
                    route="/proxies/"+urllib.parse.quote(group,safe="")
                    api(route,{"name":name})
                    if api(route).get("now")!=name:
                        raise RuntimeError("Не удалось выбрать ноду")
                ds,us,errors=[],[],[]
                for i in range(1,a.rounds+1):
                    for upload,values in ((False,ds),(True,us)):
                        direction="UP" if upload else "DOWN"
                        label="Отдача" if upload else "Загрузка"
                        print(f"  {i}/{a.rounds} {label} ...",end="",flush=True)
                        v,t,e=bench(a,proxy,upload,str(payload))
                        print(f" {v:.2f} Мбит/с" if v is not None else f" ОШИБКА: {terminal(e)}",flush=True)
                        if v is not None:
                            values.append(v)
                        if e:
                            errors.append(direction+": "+e)
                        details.append(dict(node=name,round=i,direction=direction,mbps=v,ttfb_ms=t,error_type=error_type(e,upload),error=e))
                        save()
                rows.append(dict(node=name,download_mbps=med(ds),upload_mbps=med(us),down_ok=len(ds),up_ok=len(us),errors="; ".join(errors)))
                save()
                print(f"{label_name}: загрузка={med(ds)} отдача={med(us)} Мбит/с (загрузка {len(ds)}/{a.rounds}, отдача {len(us)}/{a.rounds})")
        except KeyboardInterrupt:
            print("\nПрервано; завершённые результаты сохранены.")
        finally:
            if proc is not None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            if log is not None:
                log.close()
    display(rows)
    if rows:
        print("Медиана нод (загрузка/отдача):",med([r["download_mbps"] for r in rows if r["node"]!="DIRECT baseline" and r["down_ok"]==a.rounds]),med([r["upload_mbps"] for r in rows if r["node"]!="DIRECT baseline" and r["up_ok"]==a.rounds]),"Мбит/с")
        print("Отчёт:",path)
    if details:
        print("Отдельные замеры:",detail_path)
    return rows

def select_nodes(proxies):
    names=[x["name"] for x in proxies]
    for i,name in enumerate(names,1):
        print(f"{i:3}. {terminal(name)}")
    while True:
        raw=input("Номера нод через запятую (Enter — все): ").strip()
        if not raw:
            return set(names)
        try:
            indices=[int(x.strip()) for x in raw.split(",")]
            if not all(1<=i<=len(names) for i in indices):
                raise ValueError()
            return {names[i-1] for i in indices}
        except ValueError:
            print("Некорректный выбор. Повторите.")

def ask_int(label,default):
    while True:
        raw=input(f"{label} [{default}]: ").strip()
        if not raw:
            return default
        try:
            return positive(raw)
        except (ValueError,argparse.ArgumentTypeError):
            print("Введите положительное целое число.")

def history():
    files=sorted(pathlib.Path.cwd().glob("fastconnect-speedtest*.csv"),key=lambda x:x.stat().st_mtime,reverse=True)
    files=[f for f in files if not f.stem.endswith("_measurements")]
    if not files:
        print("В текущем каталоге нет отчётов.")
        return
    for i,f in enumerate(files[:30],1):
        print(f"{i:2}. {terminal(f.name)}")
    raw=input("Номер отчёта (Enter — назад): ").strip()
    if raw:
        try:
            i=int(raw)
            if not 1<=i<=min(30,len(files)):
                raise ValueError()
            with files[i-1].open(encoding="utf-8-sig",newline="") as f:
                rows=list(csv.DictReader(f))
            for r in rows:
                for k in ("download_mbps","upload_mbps"):
                    r[k]=float(r[k]) if r[k] else None
            display(rows)
        except (ValueError,KeyError,OSError):
            print("Некорректный отчёт или номер.")

def menu(a):
    proxies=None
    while True:
        print("\n"+color("◆ FASTCONNECT SPEEDTEST "+VERSION))
        print(f"Хост: {HOST} | {terminal(os.uname().machine)}")
        print("[1] Полный тест (по умолчанию)\n[2] Быстрый тест\n[3] Прямое подключение (DIRECT)\n[4] Пользовательский тест\n[5] История тестирования\n[0] Выход")
        try:
            choice=input("Выберите пункт [1]: ").strip() or "1"
            if choice=="0":
                return
            if choice=="5":
                history()
                continue
            if choice not in ("1","2","3","4"):
                print("Некорректный пункт")
                continue
            opts=argparse.Namespace(**vars(a))
            for k,v in DEFAULTS.items():
                setattr(opts,k,v)
            opts.no_baseline=False
            opts.output=None
            selected=None
            if choice!="3" and proxies is None:
                proxies=load_nodes()
            if choice=="2":
                opts.rounds=1
            if choice=="4":
                selected=select_nodes(proxies)
                for k,label in [("rounds","Количество замеров"),("download_mb","Объём загрузки, МБ"),("upload_mb","Объём отдачи, МБ"),("timeout","Таймаут запроса, сек.")]:
                    setattr(opts,k,ask_int(label,getattr(opts,k)))
                opts.no_baseline=input("Тест прямого подключения [Д/н]: ").strip().lower() in ("n","no","н","нет")
            benchmark(opts,None if choice=="3" else proxies,selected)
        except (EOFError,KeyboardInterrupt):
            print("\nВыход в командную строку.")
            return
        except Exception as e:
            # Do not expose subscription URLs or credentials in exceptions.
            print("Ошибка тестирования:",type(e).__name__)

def main(argv=None):
    if argv is None:
        argv=sys.argv[1:]
    p=argparse.ArgumentParser(description="FastConnect SpeedTest")
    for k,v in DEFAULTS.items():
        p.add_argument("--"+k.replace("_","-"),type=positive,default=v)
    p.add_argument("--mihomo")
    p.add_argument("--output")
    p.add_argument("--proxy-port",type=port,default=17890)
    p.add_argument("--api-port",type=port,default=19090)
    p.add_argument("--direct-only",action="store_true")
    p.add_argument("--filter",help="Часть имени ноды без учёта регистра")
    p.add_argument("--no-baseline",action="store_true")
    p.add_argument("--menu",action="store_true")
    a=p.parse_args(argv)
    if a.menu or not argv:
        if not sys.stdin.isatty():
            p.error("Для меню требуется интерактивный терминал")
        menu(a)
        return
    try:
        proxies=None if a.direct_only else load_nodes()
        selected=None if not a.filter or proxies is None else {x["name"] for x in proxies if a.filter.casefold() in x["name"].casefold()}
        benchmark(a,proxies,selected)
    except (Exception,KeyboardInterrupt) as e:
        print("Ошибка тестирования:",type(e).__name__,file=sys.stderr)
        raise SystemExit(1)

if __name__=="__main__":
    main()
