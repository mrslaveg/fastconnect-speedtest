#!/usr/bin/env python3
"""FastConnect SpeedTest v0.4 development candidate."""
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
import base64
import platform
import hashlib
import uuid
from datetime import datetime, timezone

VERSION = "0.4.0-dev"
CLEAN_ENV = {k:v for k,v in os.environ.items() if k.lower() not in ("http_proxy","https_proxy","all_proxy","no_proxy","cloudflare_speedtest_token")}
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
DEFAULTS = dict(rounds=3, download_mb=50, upload_mb=50, timeout=30)
HOST = re.sub(r"[^a-zA-Z0-9._-]", "_", socket.gethostname())
FIELDS = ["node","profile","outbound_tag","server_address","server_port","protocol","transport","security","connection_id","download_mbps","upload_mbps","down_ok","up_ok","down_failed","up_failed","errors","download_pct_median","upload_pct_median","speedtest_version","core","core_version","timestamp_utc","host","architecture","rounds","download_mb","upload_mb","timeout","health","median_method"]

def device_hwid(explicit=None):
    """Return a stable, app-scoped random identifier; never read machine-id."""
    if explicit:
        if not re.fullmatch(r"[A-Za-z0-9=-]{10,64}", explicit):
            raise ValueError("HWID должен содержать 10–64 латинских букв, цифр, = или -")
        return explicit
    path = pathlib.Path.home()/".local"/"share"/"fastconnect-speedtest"/"device-id"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    try:
        value = path.read_text().strip()
        if re.fullmatch(r"fc-[A-Za-z0-9-]{20,60}", value):
            return value
    except OSError:
        pass
    value = "fc-" + base64.b64encode(secrets.token_bytes(24)).decode().rstrip("=").replace("+","-").replace("/","-")
    try:
        fd = os.open(path, os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,"O_NOFOLLOW",0), 0o600)
    except FileExistsError:
        value=path.read_text().strip()
        if re.fullmatch(r"fc-[A-Za-z0-9-]{20,60}",value): return value
        raise RuntimeError("Локальный HWID-файл имеет недопустимое содержимое")
    with os.fdopen(fd,"w") as f:
        f.write(value+"\n")
    return value

def fetch_subscription(url, core="mihomo", hwid=None, user_agent=None):
    """Fetch with Remnawave client headers and expose safe diagnostics."""
    if urllib.parse.urlsplit(url).scheme not in ("https","http"):
        raise ValueError("Требуется ссылка подписки HTTP(S)")
    # UA is deliberately stable and recognizable by Subscription Response Rules.
    ua = user_agent or ("v2rayN/7.10.5" if core == "xray" else "SSClash")
    headers={"User-Agent":ua,"x-hwid":hwid or device_hwid(),"x-device-os":"Linux",
             "x-ver-os":platform.release()[:64],"x-device-model":("FastConnect Speedtest " + HOST)[:128],
             "Accept-Encoding":"identity"}
    req=urllib.request.Request(url,headers=headers)
    try:
        with OPENER.open(req,timeout=30) as r:
            raw=r.read(16*1024*1024+1)
            response_headers={k.lower():v for k,v in r.headers.items()}
            status=getattr(r,"status",None)
            if not isinstance(status,int): status=r.getcode()
    except urllib.error.HTTPError as e:
        flags={k.lower():v for k,v in e.headers.items()} if e.headers else {}
        body=e.read(16*1024*1024+1)
        ctype=flags.get("content-type","unknown")
        failure_meta={"http_status":e.code,"content_type":ctype,"size_bytes":len(body)}
        print(diagnostic_line(failure_meta,response_diagnostics(body,core,ctype)))
        e.close()
        if flags.get("x-hwid-max-devices-reached")=="true" or flags.get("x-hwid-limit")=="true":
            raise ValueError("Remnawave сообщил: достигнут лимит HWID устройств") from None
        if flags.get("x-hwid-not-supported")=="true":
            raise ValueError("Remnawave не принял HWID для этой подписки; проверьте лимит устройств") from None
        raise ValueError(f"Ошибка выдачи подписки: HTTP {e.code}") from None
    if len(raw)>16*1024*1024:
        too_large=raw[:16*1024*1024]
        meta={"http_status":status,"content_type":response_headers.get("content-type","unknown"),"size_bytes":f">{len(too_large)}"}
        print(diagnostic_line(meta,response_diagnostics(too_large,core,meta["content_type"])))
        raise ValueError("Слишком большая подписка")
    if response_headers.get("x-hwid-max-devices-reached")=="true" or response_headers.get("x-hwid-limit")=="true":
        raise ValueError("Remnawave сообщил: достигнут лимит HWID устройств")
    if response_headers.get("x-hwid-not-supported")=="true":
        raise ValueError("Remnawave сообщил, что HWID не поддержан или не принят")
    return raw, {"headers":response_headers,"http_status":status,"content_type":response_headers.get("content-type","unknown"),"size_bytes":len(raw)}

def xray_share_uri(line):
    """Convert common Xray share-link schemes to one Xray outbound."""
    u=urllib.parse.urlsplit(line.strip())
    scheme=u.scheme.lower()
    q=urllib.parse.parse_qs(u.query)
    tag=urllib.parse.unquote(u.fragment) or f"{scheme}-{u.hostname or 'node'}"
    if scheme=="vmess":
        encoded=u.netloc
        obj=json.loads(base64.b64decode(encoded+"="*((-len(encoded))%4)))
        host=obj.get("add"); port=int(obj.get("port",0)); uid=obj.get("id")
        if not host or not port or not uid: raise ValueError("неполная vmess ссылка")
        protocol="vmess"; user={"id":uid,"alterId":int(obj.get("aid",0)),"security":obj.get("scy","auto")}
        network=obj.get("net","raw"); security="tls" if obj.get("tls") else "none"
        q={k:[v] for k,v in {"type":obj.get("type","none"),"host":obj.get("host",""),"path":obj.get("path",""),"sni":obj.get("sni",host),"alpn":obj.get("alpn","")}.items()}
    else:
        if scheme not in ("vless","trojan","ss"): raise ValueError("неподдерживаемая схема")
        if not u.hostname or not u.port: raise ValueError("не указан сервер или порт")
        host=u.hostname; port=u.port; network=q.get("type",["raw"])[0]; security=q.get("security",["tls" if scheme=="trojan" else "none"])[0]
        if scheme=="ss":
            raw_user=urllib.parse.unquote(u.username or "")
            if not u.password:
                try: raw_user=base64.urlsafe_b64decode(raw_user+"="*((-len(raw_user))%4)).decode()
                except Exception: pass
            method,sep,password=raw_user.partition(":")
            if not sep or not method or not password: raise ValueError("некорректная ss ссылка")
            protocol="shadowsocks"; user={"method":method,"password":password}
        elif scheme=="vless":
            protocol="vless"; user={"id":urllib.parse.unquote(u.username or ""),"encryption":q.get("encryption",["none"])[0]}
            if q.get("flow"): user["flow"]=q["flow"][0]
            if q.get("packetEncoding"): user["packetEncoding"]=q["packetEncoding"][0]
        else:
            protocol="trojan"; user={"password":urllib.parse.unquote(u.username or "")}
    outbound={"tag":tag,"protocol":protocol,"settings":{"servers":[{"address":host,"port":port,**user}]} if protocol in ("trojan","shadowsocks") else {"vnext":[{"address":host,"port":port,"users":[user]}]}}
    # Xray accepts both `network` and the newer `method` spelling. Keep
    # `network` for compatibility with the generator's deployed JSON schema.
    network={"tcp":"raw","splithttp":"xhttp"}.get(network,network)
    stream={"network":network,"security":security}
    if security=="tls":
        tls={"serverName":q.get("sni",[host])[0],"allowInsecure":q.get("allowInsecure",q.get("insecure",["false"]))[0].lower() in ("1","true","yes")}
        if q.get("fp"): tls["fingerprint"]=q["fp"][0]
        if q.get("alpn"): tls["alpn"]=q["alpn"][0].split(",")
        stream["tlsSettings"]=tls
    elif security=="reality":
        stream["realitySettings"]={"serverName":q.get("sni",[host])[0],"fingerprint":q.get("fp",["chrome"])[0],"publicKey":q.get("pbk",[""])[0],"shortId":q.get("sid",[""])[0],"spiderX":q.get("spx",[""])[0]}
    path=q.get("path",[""])[0]; server=q.get("host",[""])[0]
    if network=="ws": stream["wsSettings"]={"path":path,"headers":{"Host":server or host}}
    elif network=="grpc": stream["grpcSettings"]={"serviceName":q.get("serviceName",[path.lstrip("/")])[0],"multiMode":q.get("mode",["gun"])[0]=="multi"}
    elif network in ("xhttp","splithttp"): stream["xhttpSettings"]={"path":path,"host":server,"mode":q.get("mode",["auto"])[0]}
    elif network=="httpupgrade": stream["httpupgradeSettings"]={"path":path,"host":server or host}
    elif network=="raw":
        raw_settings={"header":{"type":"none"}}
        if q.get("headerType")==["http"]:
            raw_settings={"header":{"type":"http","request":{"path":[path or "/"],"headers":{"Host":[server or host]}}}}
        stream["rawSettings"]=raw_settings
    if protocol=="vless" and q.get("decryption"):
        outbound["settings"]["decryption"]=q["decryption"][0]
    if network=="xhttp" and q.get("extra"):
        try:
            extra=json.loads(q["extra"][0])
        except (json.JSONDecodeError,TypeError) as e:
            raise ValueError("некорректный JSON параметра extra для XHTTP") from None
        if not isinstance(extra,dict): raise ValueError("параметр extra для XHTTP должен быть JSON-объектом")
        stream["xhttpSettings"]["extra"]=extra
    outbound["streamSettings"]=stream
    return outbound

URI_SCHEMES=("vless","vmess","trojan","ss")
DIRECT_PROTOCOLS={"freedom","blackhole","dns","loopback"}
SERVER_PROTOCOLS={"vless","vmess","trojan","shadowsocks","socks","http","wireguard"}

def _connection_id(address, port, protocol, transport, security, options=None):
    # This descriptor intentionally excludes credentials and display tags. The
    # digest remains stable across subscription ordering, tag suffix changes,
    # and different client UUIDs while distinguishing transport variants.
    host=str(address or "").strip().lower().rstrip(".")
    transport=str(transport or "tcp").lower()
    if transport=="raw": transport="tcp"
    descriptor={"address":host,"port":port,"protocol":str(protocol or "").lower(),"transport":transport,"security":str(security or "none").lower(),"options":options or {}}
    payload=json.dumps(descriptor,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
    return "fc-"+hashlib.sha256(payload).hexdigest()[:20]

def xray_connection_metadata(outbound, profile=""):
    protocol=str(outbound.get("protocol","")).lower()
    settings=outbound.get("settings",{})
    if protocol in ("vless","vmess"):
        endpoints=settings.get("vnext",[]) if isinstance(settings,dict) else []
    elif protocol=="wireguard":
        endpoints=settings.get("peers",[]) if isinstance(settings,dict) else []
    else:
        endpoints=settings.get("servers",[]) if isinstance(settings,dict) else []
    endpoint=endpoints[0] if isinstance(endpoints,list) and endpoints and isinstance(endpoints[0],dict) else {}
    address=endpoint.get("address")
    port=endpoint.get("port")
    try: port=int(port)
    except (TypeError,ValueError): port=""
    if protocol=="wireguard" and not address:
        value=str(endpoint.get("endpoint", ""))
        parsed=urllib.parse.urlsplit("//"+value)
        address=parsed.hostname
        port=parsed.port
    stream=outbound.get("streamSettings",{})
    stream=stream if isinstance(stream,dict) else {}
    transport=str(stream.get("network") or "tcp").lower()
    if transport=="splithttp": transport="xhttp"
    security=str(stream.get("security") or "none").lower()
    options={}
    transport_key={"tcp":"raw","raw":"raw","ws":"ws","grpc":"grpc","xhttp":"xhttp","httpupgrade":"httpupgrade"}.get(transport)
    transport_settings=stream.get(transport_key+"Settings",{}) if transport_key else {}
    if isinstance(transport_settings,dict):
        if transport_key=="ws": options["transport"]={"path":transport_settings.get("path",""),"host":transport_settings.get("headers",{}).get("Host","")}
        elif transport_key=="grpc": options["transport"]={"serviceName":transport_settings.get("serviceName",""),"multiMode":transport_settings.get("multiMode",False)}
        elif transport_key=="xhttp": options["transport"]={k:transport_settings[k] for k in ("path","host","mode","extra") if k in transport_settings}
        elif transport_key=="httpupgrade": options["transport"]={k:transport_settings[k] for k in ("path","host") if k in transport_settings}
        elif transport_key=="raw":
            header=transport_settings.get("header",{})
            if header.get("type") not in (None,"none"):
                options["transport"]=transport_settings
    security_key={"tls":"tlsSettings","reality":"realitySettings"}.get(security)
    if security_key and isinstance(stream.get(security_key),dict):
        source=stream[security_key]
        fields=("serverName","fingerprint","alpn","allowInsecure") if security=="tls" else ("serverName","fingerprint","publicKey","shortId","spiderX")
        options["security"]={key:source[key] for key in fields if key in source and source[key] is not None and source[key]!=""}
    identity=_connection_id(address,port,protocol,transport,security,options)
    return {"profile":str(profile or ""),"outbound_tag":str(outbound.get("tag") or ""),"server_address":str(address or ""),"server_port":port if isinstance(port,int) else "","protocol":protocol,"transport":"tcp" if transport=="raw" else transport,"security":security,"connection_id":identity}

def mihomo_connection_metadata(proxy):
    protocol=str(proxy.get("type","")).lower()
    protocol={"ss":"shadowsocks"}.get(protocol,protocol)
    transport=str(proxy.get("network") or "").lower()
    opts=proxy.get("ws-opts") or proxy.get("grpc-opts") or proxy.get("http-opts") or proxy.get("h2-opts") or proxy.get("httpupgrade-opts") or proxy.get("xhttp-opts") or {}
    if not transport:
        transport=next((key.removesuffix("-opts") for key in ("ws-opts","grpc-opts","http-opts","h2-opts","httpupgrade-opts","xhttp-opts") if proxy.get(key)),"tcp")
    tls=proxy.get("tls")
    reality=proxy.get("reality-opts") or proxy.get("reality") or (tls.get("reality-opts") if isinstance(tls,dict) else None)
    security="reality" if reality else "tls" if proxy.get("tls") or proxy.get("servername") or proxy.get("sni") else "none"
    options={}
    transport_options={}
    if transport=="ws":
        transport_options={"path":opts.get("path","")}
        headers=opts.get("headers",{})
        if isinstance(headers,dict): transport_options["host"]=headers.get("Host",headers.get("host",""))
    elif transport=="grpc": transport_options={"serviceName":opts.get("grpc-service-name",opts.get("service-name",""))}
    elif transport in ("http","h2","httpupgrade","xhttp"):
        transport_options={key:opts[key] for key in ("path","host","mode","extra") if key in opts}
    if transport_options: options["transport"]=transport_options
    security_options={}
    if isinstance(tls,dict):
        for key in ("servername","sni","fingerprint","client-fingerprint","alpn","skip-cert-verify"):
            if tls.get(key) is not None: security_options[{"servername":"serverName","sni":"serverName","fingerprint":"fingerprint","client-fingerprint":"fingerprint","skip-cert-verify":"allowInsecure"}.get(key,key)]=tls[key]
    if reality and isinstance(reality,dict):
        for key in ("public-key","publicKey","short-id","shortId","shortid","server-name","servername","fingerprint","spider-x","spiderX"):
            if reality.get(key) is not None:
                normalized={"public-key":"publicKey","short-id":"shortId","shortid":"shortId","server-name":"serverName","servername":"serverName","spider-x":"spiderX"}.get(key,key)
                security_options[normalized]=reality[key]
    for key in ("servername","sni","client-fingerprint"):
        if proxy.get(key): security_options[{"servername":"serverName","sni":"serverName","client-fingerprint":"fingerprint"}[key]]=proxy[key]
    if security_options: options["security"]=security_options
    address=proxy.get("server","")
    port=proxy.get("port","")
    try: port=int(port)
    except (TypeError,ValueError): port=""
    identity=_connection_id(address,port,protocol,transport,security,options)
    return {"profile":str(proxy.get("_fc_profile") or ""),"outbound_tag":str(proxy.get("name") or ""),"server_address":str(address or ""),"server_port":port if isinstance(port,int) else "","protocol":protocol,"transport":"tcp" if transport in ("raw","tcp") else transport,"security":security,"connection_id":identity}

def _outbound_has_server(outbound):
    """Reject routing/service outbounds and malformed entries without endpoints."""
    protocol=outbound.get("protocol","").lower()
    settings=outbound.get("settings")
    if protocol not in SERVER_PROTOCOLS or not isinstance(settings,dict):
        return False
    if protocol in ("vless","vmess"):
        entries=settings.get("vnext")
    elif protocol=="wireguard":
        entries=settings.get("peers")
        return isinstance(entries,list) and any(isinstance(p,dict) and p.get("endpoint") for p in entries)
    else:
        entries=settings.get("servers")
    if not isinstance(entries,list) or not entries:
        return False
    return any(isinstance(item,dict) and isinstance(item.get("address"),str) and item.get("address") and isinstance(item.get("port"),int) and 1<=item["port"]<=65535 for item in entries)

def proxy_outbounds(config):
    outbounds=config.get("outbounds") if isinstance(config,dict) else None
    if not isinstance(outbounds,list): return []
    return [o for o in outbounds if isinstance(o,dict) and isinstance(o.get("protocol"),str) and _outbound_has_server(o)]

def xray_balancer_memberships(config, candidates=None):
    """Map server outbound tags to balancer tags using Xray prefix selectors."""
    candidates=proxy_outbounds(config) if candidates is None else candidates
    tags={o.get("tag") for o in candidates if isinstance(o.get("tag"),str)}
    routing=config.get("routing",{}) if isinstance(config,dict) else {}
    balancers=routing.get("balancers",[]) if isinstance(routing,dict) else []
    memberships={tag:[] for tag in tags}
    if not isinstance(balancers,list): return memberships
    for balancer in balancers:
        if not isinstance(balancer,dict): continue
        name=balancer.get("tag")
        selectors=balancer.get("selector",[])
        if not isinstance(selectors,list): continue
        for tag in tags:
            if any(isinstance(prefix,str) and prefix and tag.startswith(prefix) for prefix in selectors):
                memberships[tag].append(name if isinstance(name,str) and name else "балансировщик")
        fallback=balancer.get("fallbackTag")
        if isinstance(fallback,str) and fallback in memberships:
            memberships[fallback].append((name if isinstance(name,str) and name else "балансировщик")+" (fallback)")
    return memberships

def _decoded_uri_lines(text):
    lines=[line.strip() for line in text.splitlines() if line.strip()]
    if lines and all(line.split(":",1)[0].lower() in URI_SCHEMES for line in lines):
        return lines
    return []

def response_diagnostics(raw, core, content_type="unknown"):
    """Summarize only safe response metadata; never include body/config values."""
    text=raw.decode("utf-8-sig",errors="replace").strip()
    ctype=(content_type or "unknown").split(";",1)[0].strip().lower()
    info={"content_type":ctype or "unknown","size_bytes":len(raw),"detected_format":"unknown","root_json_type":"not-json","configuration_count":0,"outbound_count":0,"proxy_outbound_count":0,"parse_note":""}
    if not text:
        info["parse_note"]="пустое тело ответа"
        return info
    try:
        root=json.loads(text)
        info["root_json_type"]="array" if isinstance(root,list) else "object" if isinstance(root,dict) else type(root).__name__
        configs=root if isinstance(root,list) else [root] if isinstance(root,dict) else []
        info["configuration_count"]=len(configs)
        info["outbound_count"]=sum(len(c.get("outbounds",[])) for c in configs if isinstance(c,dict) and isinstance(c.get("outbounds"),list))
        info["proxy_outbound_count"]=sum(len(proxy_outbounds(c)) for c in configs if isinstance(c,dict))
        info["detected_format"]="xray-json-array" if isinstance(root,list) else "xray-json-object" if isinstance(root,dict) else "json-"+info["root_json_type"]
        if isinstance(root,list) and all(isinstance(item,str) for item in root):
            info["detected_format"]="xray-uri-json-array"
            info["configuration_count"]=len(root)
            info["outbound_count"]=sum(1 for _ in root)
            info["proxy_outbound_count"]=len(root)
        return info
    except json.JSONDecodeError as e:
        info["parse_note"]=f"JSON syntax error at line {e.lineno}, column {e.colno}"
    lines=_decoded_uri_lines(text)
    if lines:
        info.update(detected_format="xray-share-uri-list",root_json_type="not-json",configuration_count=len(lines),outbound_count=len(lines),proxy_outbound_count=len(lines),parse_note="")
        return info
    if core=="xray":
        encoded=re.sub(r"\s+","",text)
        try:
            decoded=base64.b64decode(encoded+"="*((-len(encoded))%4),validate=True).decode()
            lines=_decoded_uri_lines(decoded)
            if lines:
                info.update(detected_format="xray-share-uri-base64",configuration_count=len(lines),outbound_count=len(lines),proxy_outbound_count=len(lines),parse_note="")
                return info
        except (ValueError,UnicodeDecodeError):
            pass
    if core=="mihomo":
        try:
            import yaml
            config=yaml.safe_load(text)
            info["root_json_type"]="yaml-"+type(config).__name__
            if isinstance(config,dict) and isinstance(config.get("proxies"),list):
                info.update(detected_format="mihomo-yaml",configuration_count=1,outbound_count=len(config["proxies"]),proxy_outbound_count=sum(1 for p in config["proxies"] if isinstance(p,dict) and p.get("type") not in DIRECT_PROTOCOLS and p.get("type") not in ("select","url-test","fallback","load-balance","relay")),parse_note="")
            else:
                info["detected_format"]="yaml" if "yaml" in ctype or text.startswith(("proxies:","port:","mixed-port:")) else "unknown"
        except Exception:
            info["detected_format"]="yaml" if "yaml" in ctype or text.startswith(("proxies:","port:","mixed-port:")) else "unknown"
    return info

def diagnostic_line(meta, info):
    return (f"Подписка: HTTP {meta.get('http_status','?')}, Content-Type={meta.get('content_type','unknown')[:100]}, "
            f"bytes={meta.get('size_bytes',info.get('size_bytes',0))}, format={info.get('detected_format','unknown')}, "
            f"root={info.get('root_json_type','unknown')}, configs={info.get('configuration_count',0)}, "
            f"outbounds={info.get('outbound_count',0)} (proxy={info.get('proxy_outbound_count',0)})")

def _configs_to_xray(configs):
    records={}
    outbound_total=0
    for index,config in enumerate(configs,1):
        if not isinstance(config,dict):
            raise ValueError(f"Xray JSON: элемент конфигурации {index} имеет тип {type(config).__name__}, ожидался object")
        outbounds=config.get("outbounds")
        if not isinstance(outbounds,list):
            raise ValueError(f"Xray JSON: конфигурация {index} не содержит массив outbounds")
        outbound_total+=len(outbounds)
        candidates=proxy_outbounds(config)
        if not candidates:
            continue
        memberships=xray_balancer_memberships(config,candidates)
        profile=terminal(config.get("remarks","")).strip()[:70]
        routing=config.get("routing",{})
        has_balancers=bool(routing.get("balancers")) if isinstance(routing,dict) else False
        for candidate_index,outbound in enumerate(candidates,1):
            tag=terminal(outbound.get("tag","")).strip()
            balancer_memberships=memberships.get(outbound.get("tag"),[])
            metadata=xray_connection_metadata(outbound,profile)
            metadata["balancers"]=balancer_memberships
            address=metadata["server_address"]
            custom_name=outbound.get("name") or outbound.get("remarks") or outbound.get("nodeName")
            if custom_name:
                candidate_name=terminal(custom_name).strip()
                rank=3
            elif balancer_memberships or (len(candidates)>1 and not has_balancers):
                candidate_name=address or tag or f"Xray node {index}-{candidate_index}"
                rank=1 if address else 0
            elif has_balancers:
                candidate_name=tag or address or f"Xray node {index}-{candidate_index}"
                rank=2 if tag else 1 if address else 0
            elif profile:
                candidate_name=profile
                rank=2
            else:
                candidate_name=tag or address or f"Xray node {index}-{candidate_index}"
                rank=2 if tag else 1 if address else 0
            metadata["display_name"]=candidate_name[:100]
            metadata["display_rank"]=rank
            node_config=json.loads(json.dumps(config))
            node_config["remarks"]=candidate_name
            node_config["outbounds"]=[json.loads(json.dumps(outbound))]
            previous=records.get(metadata["connection_id"])
            sort_key=(candidate_name.casefold(),metadata["profile"].casefold(),metadata["outbound_tag"].casefold())
            if previous is None or rank>previous["rank"] or (rank==previous["rank"] and sort_key<previous["sort_key"]):
                records[metadata["connection_id"]]={"metadata":metadata,"config":node_config,"rank":rank,"sort_key":sort_key}
    if not records:
        raise ValueError("XRAY_JSON не содержит конфигураций")
    named={}
    node_metadata={}
    for connection_id,record in sorted(records.items(),key=lambda item:(item[1]["metadata"]["display_name"].casefold(),item[0])):
        metadata=record["metadata"]
        name=metadata["display_name"] or connection_id
        if name in named:
            name=f"{name} [{connection_id[-6:]}]"
        metadata["display_name"]=name
        record["config"]["remarks"]=name
        named[name]=record["config"]
        node_metadata[name]={key:value for key,value in metadata.items() if key not in ("display_rank","display_name","balancers")}
    return {"format":"xray-json","configurations":named,"nodes":list(named),"node_metadata":node_metadata,"diagnostics":{"configuration_count":len(configs),"outbound_count":outbound_total,"proxy_outbound_count":len(records)}}

def isolate_xray_config(source, proxy_port):
    """Keep the chosen outbound and use only host DNS for the isolated speed test."""
    if not isinstance(source,dict): raise ValueError("Конфигурация выбранной ноды не является JSON object")
    cfg=json.loads(json.dumps(source))
    candidates=proxy_outbounds(cfg)
    if not candidates: raise ValueError("В выбранной конфигурации Xray отсутствует proxy outbound")
    outbound=json.loads(json.dumps(candidates[0]))
    outbound["tag"]="fc-selected"
    cfg["outbounds"]=[outbound]
    cfg["inbounds"]=[{"tag":"fc-socks","listen":"127.0.0.1","port":proxy_port,"protocol":"socks","settings":{"auth":"noauth","udp":False}}]
    cfg["routing"]={"domainStrategy":"AsIs","rules":[{"type":"field","inboundTag":["fc-socks"],"outboundTag":"fc-selected"}]}
    # Subscription DNS rules can depend on external geodata (for example
    # geosite:category-ru), and are unrelated to measuring this single outbound.
    # Removing the local DNS policy lets Xray use the host resolver without
    # requiring or modifying system geodata files.
    cfg.pop("dns",None)
    # These sections may reference the subscription's original inbounds/outbounds.
    # They are not used by the local speed test and can make Xray refuse to start
    # after we replace those listeners/routes.
    for key in ("api","observatory","burstObservatory","remarks"):
        cfg.pop(key,None)
    return cfg

def sanitize_xray_diagnostic(message, config):
    """Keep useful Xray startup errors while masking values from the config."""
    secrets_found=[]
    sensitive={"id","uuid","password","secret","token","publickey","shortid","spiderx","address","servername","host","flow","encryption"}
    def walk(value):
        if isinstance(value,dict):
            for key,item in value.items():
                if str(key).replace("_","").lower() in sensitive and isinstance(item,str) and item:
                    secrets_found.append(item)
                walk(item)
        elif isinstance(value,list):
            for item in value: walk(item)
    walk(config)
    result=str(message)
    for value in sorted(set(secrets_found),key=len,reverse=True):
        result=result.replace(value,"[redacted]")
    result=re.sub(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b","[redacted UUID]",result)
    result=re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b","[redacted IP]",result)
    return " ".join(result.split())[:600]

def parse_subscription(raw, core, content_type="unknown"):
    """Parse Xray config objects/arrays, share URI lists, or Mihomo YAML."""
    text=raw.decode("utf-8-sig",errors="replace").strip()
    if not text:
        raise ValueError("ответ подписки пустой")
    if core=="mihomo":
        import yaml
        try:
            config=yaml.safe_load(text)
        except yaml.YAMLError as e:
            mark=getattr(e,"problem_mark",None)
            where=f"строка {mark.line+1}, столбец {mark.column+1}" if mark else "позиция неизвестна"
            raise ValueError(f"ошибка YAML ({where}, {type(e).__name__})") from None
        if not isinstance(config,dict): raise ValueError(f"корневой элемент Mihomo YAML имеет тип {type(config).__name__}, ожидался object")
        if not isinstance(config.get("proxies"),list): raise ValueError("Mihomo YAML: отсутствует массив proxies")
        proxies=[x for x in config["proxies"] if isinstance(x,dict) and isinstance(x.get("name"),str) and isinstance(x.get("server"),str) and x.get("server") and str(x.get("port","")).isdigit() and 1<=int(x["port"])<=65535 and x.get("type") not in ("direct","reject","pass","compatible","select","url-test","fallback","load-balance","relay")]
        if not proxies: raise ValueError("Mihomo YAML: массив proxies не содержит отдельных proxy outbound")
        profile=config.get("profile-name","") if isinstance(config.get("profile-name", ""),str) else ""
        unique={}
        for proxy in proxies:
            metadata=mihomo_connection_metadata(proxy)
            metadata["profile"]=profile
            identity=metadata["connection_id"]
            name=proxy["name"].strip()
            rank=0 if re.fullmatch(r"(?i)(all_nodes(?:-\d+)?|proxy(?:-\d+)?)",name) else 2
            old=unique.get(identity)
            if old is None or rank>old[0] or (rank==old[0] and name.casefold()<old[1]["name"].casefold()):
                unique[identity]=(rank,proxy)
        normalized=[]
        for _,proxy in sorted(unique.values(),key=lambda entry:(entry[1]["name"].casefold(),mihomo_connection_metadata(entry[1])["connection_id"])):
            item=json.loads(json.dumps(proxy))
            item["_fc_profile"]=profile
            normalized.append(item)
        return normalized
    json_error=None
    json_parsed=False
    try:
        root=json.loads(text)
        json_parsed=True
    except json.JSONDecodeError as e:
        root=None
        json_error=f"JSON syntax error at line {e.lineno}, column {e.colno}"
    if json_parsed:
        if isinstance(root,dict):
            if not isinstance(root.get("outbounds"),list): raise ValueError("XRAY_JSON object не содержит массив outbounds")
            return _configs_to_xray([root])
        if isinstance(root,list):
            if all(isinstance(x,dict) for x in root): return _configs_to_xray(root)
            if all(isinstance(x,str) for x in root):
                try: outbounds=[xray_share_uri(x) for x in root]
                except (ValueError,TypeError) as e: raise ValueError(f"JSON-массив URI: ошибка разбора элемента ({e})") from None
                return _configs_to_xray([{"remarks":o["tag"],"outbounds":[o]} for o in outbounds])
            raise ValueError("XRAY_JSON root array должен содержать только Xray config objects либо share URI strings")
        raise ValueError(f"XRAY_JSON имеет неподдерживаемый корневой тип {type(root).__name__}; ожидается object или array")
    lines=_decoded_uri_lines(text)
    source="обычный список URI"
    base64_note=None
    if not lines:
        encoded=re.sub(r"\s+","",text)
        try:
            decoded=base64.b64decode(encoded+"="*((-len(encoded))%4),validate=True).decode()
        except (ValueError,UnicodeDecodeError):
            decoded=""
            base64_note="Base64 decode failed (invalid alphabet or UTF-8 payload)"
        lines=_decoded_uri_lines(decoded)
        source="XRAY_BASE64"
        if decoded and not lines:
            base64_note="Base64 payload does not contain supported share URI lines"
    if lines:
        try: outbounds=[xray_share_uri(line) for line in lines]
        except (ValueError,TypeError,KeyError) as e: raise ValueError(f"{source}: ошибка разбора URI ({e})") from None
        result=_configs_to_xray([{"remarks":o["tag"],"outbounds":[o]} for o in outbounds])
        result["format"]="xray-share-uri-list" if source=="обычный список URI" else "xray-share-uri-base64"
        result["diagnostics"]["configuration_count"]=len(lines)
        return result
    reasons=[]
    if json_error: reasons.append(json_error)
    if base64_note and not ((content_type or "").lower().startswith("application/json")):
        reasons.append(base64_note)
    detail="; ".join(reasons) or "неизвестный формат"
    if "yaml" in (content_type or "").lower() or text.startswith(("proxies:","port:","mixed-port:")):
        detail="ответ похож на YAML, но для Xray требуется XRAY_JSON или список share URI"
    raise ValueError(f"Xray: {detail}; ожидается XRAY_JSON object/array, share URI list или XRAY_BASE64")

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
    for r in sorted(rows,key=lambda x:(not str(x["node"]).startswith("DIRECT"), -(x["download_mbps"] or 0))):
        d = "-" if r["download_mbps"] is None else f'{r["download_mbps"]:.2f}'
        u = "-" if r["upload_mbps"] is None else f'{r["upload_mbps"]:.2f}'
        label="DIRECT (до теста)" if r["node"] in ("DIRECT before","DIRECT baseline") else "DIRECT (после)" if r["node"]=="DIRECT after" else r["node"]
        print(f'{terminal(label)[:30]:30} {d:>10} {u:>10} {r["down_ok"]:>4}/{r["up_ok"]:<4}')

def load_nodes(core="xray", hwid=None, user_agent=None, url=None):
    if url is None:
        if not sys.stdin.isatty():
            raise RuntimeError("Для скрытого ввода подписки нужен интерактивный терминал")
        url = getpass.getpass("Ссылка подписки (скрытый ввод): ")
    raw, meta = fetch_subscription(url,core,hwid,user_agent)
    info=response_diagnostics(raw,core,meta.get("content_type","unknown"))
    print(diagnostic_line(meta,info))
    try:
        proxies = parse_subscription(raw,core,meta.get("content_type","unknown"))
    except ValueError as e:
        raise ValueError(f"{e}; {diagnostic_line(meta,info)}") from None
    names = proxies.get("nodes",[]) if core=="xray" and isinstance(proxies,dict) else [x["name"] for x in proxies]
    if not names or len(set(names)) != len(names) or "DIRECT baseline" in names:
        raise ValueError("Нет подходящих нод либо есть повторяющиеся или зарезервированные имена")
    return proxies,meta.get("headers",{})

def get_mihomo(a):
    if getattr(a,"mihomo",None):
        return a.mihomo
    helper = pathlib.Path(__file__).with_name("mihomo.sh")
    if not helper.is_file():
        if shutil.which("mihomo"):
            return shutil.which("mihomo")
        raise RuntimeError("Mihomo не найден; используйте run.sh или --mihomo")
    cache=pathlib.Path(os.getenv("XDG_CACHE_HOME",pathlib.Path.home()/".cache"))/"fastconnect-speedtest"/"bin"
    cache.mkdir(parents=True,exist_ok=True,mode=0o700)
    os.chmod(cache,0o700)
    requested=getattr(a,"mihomo_version","latest") or "latest"
    target=cache/("mihomo-"+requested.replace("/","_"))
    if not target.is_file():
        subprocess.run(["bash",str(helper),str(target),requested],check=True)
    return str(target)

def get_xray(a):
    if getattr(a,"xray",None):
        return a.xray
    helper=pathlib.Path(__file__).with_name("xray.sh")
    if not helper.is_file():
        raise RuntimeError("Не найден загрузчик Xray; используйте run.sh")
    cache=pathlib.Path(os.getenv("XDG_CACHE_HOME",pathlib.Path.home()/".cache"))/"fastconnect-speedtest"/"bin"
    cache.mkdir(parents=True,exist_ok=True,mode=0o700)
    os.chmod(cache,0o700)
    requested=getattr(a,"xray_version","latest") or "latest"
    target=cache/("xray-"+requested.replace("/","_"))
    if not target.is_file():
        try:
            subprocess.run(["bash",str(helper),str(target),requested],check=True)
        except subprocess.CalledProcessError as e:
            raise RuntimeError(f"Не удалось загрузить Xray из официального релиза (код {e.returncode}); см. причину загрузчика выше") from None
    return str(target)

def error_type(error, upload=False):
    if not error:
        return ""
    if "curl=28" in error:
        return "timeout_with_interim_http_response" if upload and "HTTP=100" in error else "timeout"
    if "curl=56" in error:
        return "receive_or_connection_error"
    if "partial_transfer" in error:
        return "partial_transfer"
    return "transfer_or_http_error"

def bench(a, proxy, upload, payload):
    target=f'https://speed.cloudflare.com/__up?bytes={a.upload_mb*1000000}' if upload else f'https://speed.cloudflare.com/__down?bytes={a.download_mb*1000000}&nonce={secrets.token_hex(6)}'
    cmd=['curl','-q','--silent','--show-error','--fail','--connect-timeout','5','--max-time',str(a.timeout),'--output',os.devnull,'--write-out','%{http_code} %{size_download} %{size_upload} %{speed_download} %{speed_upload} %{time_starttransfer}']
    token=os.getenv("CLOUDFLARE_SPEEDTEST_TOKEN")
    curl_config=None
    if token:
        if any(c in token for c in "\r\n\0\""):
            return None,None,"invalid_cloudflare_token_format"
        # Feed secrets over stdin, never through argv or reports.
        cmd += ["--config","-"]
        curl_config=f'header = "Authorization: Bearer {token}"\n'
    if proxy: cmd+=['--proxy',f'socks5h://127.0.0.1:{a.proxy_port}','--noproxy','']
    else: cmd+=['--noproxy','*']
    if upload: cmd+=['--header','Content-Type: application/octet-stream','--data-binary','@'+payload]
    r=subprocess.run(cmd+[target],capture_output=True,text=True,input=curl_config,env=CLEAN_ENV)
    try:
        code,down,up,sd,su,tt=map(float,r.stdout.split()); expected=(a.upload_mb if upload else a.download_mb)*1000000
        actual=up if upload else down
        if r.returncode or not 200<=code<300:
            return None,None,f'curl={r.returncode}, HTTP={int(code)}, bytes={int(actual)}: {r.stderr.strip()}'
        if actual != expected:
            return None,None,f'partial_transfer, HTTP={int(code)}, bytes={int(actual)}/{int(expected)}'
        return (su if upload else sd)*8/1e6,tt*1000,''
    except ValueError: return None,None,'invalid curl output'

def benchmark(a, proxies=None, selected=None):
    if not shutil.which("curl"):
        raise RuntimeError("Требуется curl")
    if a.proxy_port == a.api_port and proxies:
        raise ValueError("Порты прокси и API должны различаться")
    core_version="DIRECT"
    xray_base=None
    xray_configurations=None
    node_metadata={}
    if proxies is None:
        names=[]
    elif getattr(a,"core","mihomo")=="xray":
        if not isinstance(proxies,dict) or proxies.get("format") not in ("xray-json","xray-share-uri-list","xray-share-uri-base64"):
            raise ValueError("Xray требует распознанную XRAY_JSON или share URI подписку")
        xray_configurations=proxies.get("configurations")
        xray_base=proxies.get("config")
        node_metadata=proxies.get("node_metadata",{})
        names=[n for n in proxies["nodes"] if selected is None or n in selected]
    else:
        for proxy_config in proxies:
            metadata=mihomo_connection_metadata(proxy_config)
            metadata["profile"]=str(proxy_config.get("_fc_profile") or "")
            node_metadata[proxy_config["name"]]=metadata
        names=[x["name"] for x in proxies if selected is None or x["name"] in selected]
    if proxies is not None and not names:
        raise ValueError("Нет подходящих нод")
    names = (["DIRECT before"] if not a.no_baseline or proxies is None else []) + names
    path = pathlib.Path(a.output) if a.output else report_path()
    detail_path = path.with_name(path.stem+"_measurements.csv")
    if path == detail_path:
        raise ValueError("Некорректный путь отчёта")
    rows, details = [], []
    def save():
        fleet = [r for r in rows if not str(r["node"]).startswith("DIRECT")]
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
        os.chmod(directory,0o700)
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
                for port_number in (a.proxy_port,a.api_port):
                    with socket.socket() as sock:
                        sock.bind(("127.0.0.1",port_number))
                if getattr(a,"core","mihomo")=="mihomo":
                    import yaml
                    secret=secrets.token_hex(24)
                    group="FC-BENCH-"+secret[:8]
                    def api(path, data=None):
                        req=urllib.request.Request(f"http://127.0.0.1:{a.api_port}"+path,data=None if data is None else json.dumps(data).encode(),headers={"Authorization":"Bearer "+secret,"Content-Type":"application/json"},method="GET" if data is None else "PUT")
                        with OPENER.open(req,timeout=10) as r:
                            return json.loads(r.read() or b"null")
                    safe_proxies=[{key:value for key,value in item.items() if not key.startswith("_fc_")} for item in proxies]
                    cfg={"mixed-port":a.proxy_port,"allow-lan":False,"bind-address":"127.0.0.1","mode":"rule","log-level":"warning","external-controller":f"127.0.0.1:{a.api_port}","secret":secret,"ipv6":False,"proxies":safe_proxies,"proxy-groups":[{"name":group,"type":"select","proxies":[n for n in names if not str(n).startswith("DIRECT")]}],"rules":["MATCH,"+group]}
                    (d/"config.yaml").write_text(yaml.safe_dump(cfg,allow_unicode=True))
                    exe=get_mihomo(a)
                    log=(d/"mihomo.log").open("w+")
                    proc=subprocess.Popen([exe,"-d",str(d),"-f",str(d/"config.yaml")],stdout=log,stderr=log,env=CLEAN_ENV)
                    for _ in range(60):
                        if proc.poll() is not None: raise RuntimeError("Mihomo завершился; проверьте конфигурацию и порты")
                        try:
                            version=api("/version").get("version","unknown")
                            break
                        except Exception: time.sleep(.5)
                    else: raise RuntimeError("API Mihomo не готов")
                else:
                    exe=get_xray(a)
                    version=subprocess.run([exe,"version"],capture_output=True,text=True,env=CLEAN_ENV,timeout=10).stdout.splitlines()[0][:80]
            for idx,name in enumerate(names,1):
                label_name = "DIRECT (до теста)" if name in ("DIRECT before","DIRECT baseline") else terminal(name)
                print(f"\n[{idx}/{len(names)}] {label_name}",flush=True)
                proxy=not str(name).startswith("DIRECT")
                if proxy:
                    if getattr(a,"core","mihomo")=="mihomo":
                        route="/proxies/"+urllib.parse.quote(group,safe="")
                        api(route,{"name":name})
                        if api(route).get("now")!=name: raise RuntimeError("Не удалось выбрать ноду")
                    else:
                        if proc is not None:
                            proc.terminate(); proc.wait(timeout=5); proc=None
                            if log is not None: log.close(); log=None
                        source=(xray_configurations or {}).get(name) if xray_configurations else xray_base
                        if not isinstance(source,dict): raise RuntimeError("Конфигурация выбранной ноды отсутствует")
                        cfg=isolate_xray_config(source,a.proxy_port)
                        (d/"config.json").write_text(json.dumps(cfg))
                        check=subprocess.run([exe,"run","-test","-c",str(d/"config.json")],capture_output=True,text=True,env=CLEAN_ENV,timeout=30)
                        if check.returncode:
                            reason=sanitize_xray_diagnostic(check.stderr or check.stdout,cfg)
                            raise RuntimeError("Xray отклонил конфигурацию ноды"+(": "+reason if reason else ""))
                        log=(d/"xray.log").open("w+")
                        proc=subprocess.Popen([exe,"run","-c",str(d/"config.json")],stdout=log,stderr=log,env=CLEAN_ENV)
                        for _ in range(40):
                            if proc.poll() is not None:
                                log.flush(); log.seek(0)
                                reason=sanitize_xray_diagnostic(log.read(),cfg)
                                raise RuntimeError("Xray завершился при старте"+(": "+reason if reason else "; проверьте конфигурацию подписки"))
                            try:
                                with socket.create_connection(("127.0.0.1",a.proxy_port),timeout=.25): pass
                                break
                            except OSError: time.sleep(.25)
                        else: raise RuntimeError("SOCKS интерфейс Xray не готов")
                ds,us,errors=[],[],[]
                if proxy:
                    # Throw away a short warm-up; it establishes DNS/TLS/route state.
                    warm,warm_t,warm_e=bench(a,True,False,str(payload))
                    details.append(dict(node=name,round=0,direction="WARMUP",mbps=warm,ttfb_ms=warm_t,error_type=error_type(warm_e),error=warm_e))
                    save()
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
                ok=len(ds)+len(us)
                row=dict(node=name,download_mbps=med(ds),upload_mbps=med(us),down_ok=len(ds),up_ok=len(us),down_failed=a.rounds-len(ds),up_failed=a.rounds-len(us),errors="; ".join(errors),health="полностью доступна" if len(ds)==a.rounds and len(us)==a.rounds else "частично доступна" if ok else "недоступна",median_method="медиана успешных раундов; fleet median только для нод с полным набором")
                row.update({key:node_metadata.get(name,{}).get(key,"") for key in ("profile","outbound_tag","server_address","server_port","protocol","transport","security","connection_id")})
                row.update(dict(speedtest_version=VERSION,core=getattr(a,"core","mihomo") if proxies is not None else "DIRECT",core_version=version if proxies is not None else "не запускалось",timestamp_utc=datetime.now(timezone.utc).isoformat(),host=HOST,architecture=platform.machine(),rounds=a.rounds,download_mb=a.download_mb,upload_mb=a.upload_mb,timeout=a.timeout))
                rows.append(row)
                save()
                print(f"{label_name}: загрузка={med(ds)} отдача={med(us)} Мбит/с (загрузка {len(ds)}/{a.rounds}, отдача {len(us)}/{a.rounds})")
            if proxies is not None and not a.no_baseline:
                print("\nDIRECT baseline после тестирования",flush=True)
                ds,us=[],[]
                direct_errors=[]
                for i in range(1,a.rounds+1):
                    for upload,values in ((False,ds),(True,us)):
                        direction="UP" if upload else "DOWN"
                        value,ttfb,error=bench(a,False,upload,str(payload))
                        print(f"  {i}/{a.rounds} {'Отдача' if upload else 'Загрузка'} ... {value:.2f} Мбит/с" if value is not None else f"  {i}/{a.rounds} {direction} ... ОШИБКА: {terminal(error)}",flush=True)
                        if value is not None: values.append(value)
                        if error: direct_errors.append(direction+": "+error)
                        details.append(dict(node="DIRECT after",round=i,direction=direction,mbps=value,ttfb_ms=ttfb,error_type=error_type(error,upload),error=error))
                        save()
                direct_row=dict(node="DIRECT after",download_mbps=med(ds),upload_mbps=med(us),down_ok=len(ds),up_ok=len(us),down_failed=a.rounds-len(ds),up_failed=a.rounds-len(us),errors="; ".join(direct_errors),health="полностью доступна" if len(ds)==a.rounds and len(us)==a.rounds else "частично доступна" if ds or us else "недоступна",median_method="медиана успешных раундов")
                direct_row.update(dict(speedtest_version=VERSION,core="DIRECT",core_version="не запускалось",timestamp_utc=datetime.now(timezone.utc).isoformat(),host=HOST,architecture=platform.machine(),rounds=a.rounds,download_mb=a.download_mb,upload_mb=a.upload_mb,timeout=a.timeout))
                rows.append(direct_row)
                save()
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
        print("Медиана нод (загрузка/отдача):",med([r["download_mbps"] for r in rows if not str(r["node"]).startswith("DIRECT") and r["down_ok"]==a.rounds]),med([r["upload_mbps"] for r in rows if not str(r["node"]).startswith("DIRECT") and r["up_ok"]==a.rounds]),"Мбит/с; медиана по нодам с полным набором замеров")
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
    proxies_by_core={}
    subscription_url=None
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
            core="xray"
            if choice!="3":
                print("Ядро для теста подписки: [1] Xray-core (по умолчанию)  [2] Mihomo")
                core_choice=input("Выбор ядра [1]: ").strip() or "1"
                if core_choice not in ("1","2"):
                    print("Некорректный выбор ядра")
                    continue
                core="xray" if core_choice=="1" else "mihomo"
                if core not in proxies_by_core:
                    if subscription_url is None:
                        if not sys.stdin.isatty(): raise RuntimeError("Нужен интерактивный терминал")
                        subscription_url=getpass.getpass("Ссылка подписки (скрытый ввод): ")
                    proxies_by_core[core],_=load_nodes(core,getattr(a,"hwid",None),getattr(a,"user_agent",None),subscription_url)
                proxies=proxies_by_core[core]
            else:
                proxies=None
            opts.core=core
            if choice=="2":
                opts.rounds=1
            if choice=="4":
                selected=select_nodes(proxies if core=="mihomo" else [{"name":n} for n in proxies["nodes"]])
                for k,label in [("rounds","Количество замеров"),("download_mb","Объём загрузки, МБ"),("upload_mb","Объём отдачи, МБ"),("timeout","Таймаут запроса, сек.")]:
                    setattr(opts,k,ask_int(label,getattr(opts,k)))
                opts.no_baseline=input("Тест прямого подключения [Д/н]: ").strip().lower() in ("n","no","н","нет")
            benchmark(opts,None if choice=="3" else proxies,selected)
        except (EOFError,KeyboardInterrupt):
            print("\nВыход в командную строку.")
            return
        except Exception as e:
            # Do not expose subscription URLs or credentials in exceptions.
            print("Ошибка тестирования:",str(e) if isinstance(e,(ValueError,RuntimeError)) else type(e).__name__)

def main(argv=None):
    if argv is None:
        argv=sys.argv[1:]
    p=argparse.ArgumentParser(description="FastConnect SpeedTest")
    for k,v in DEFAULTS.items():
        p.add_argument("--"+k.replace("_","-"),type=positive,default=v)
    p.add_argument("--mihomo")
    p.add_argument("--xray",help="Использовать указанный бинарный файл Xray")
    p.add_argument("--core",choices=("xray","mihomo"),default="xray")
    p.add_argument("--hwid",help="Постоянный HWID для специальной диагностики")
    p.add_argument("--user-agent",help="User-Agent для проверки Subscription Response Rules")
    p.add_argument("--xray-version",default="latest",help="Стабильный тег Xray (например v1.8.24)")
    p.add_argument("--mihomo-version",default="latest",help="Стабильный тег Mihomo (например v1.19.35)")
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
        if a.mihomo and a.core=="xray": a.core="mihomo"
        if a.hwid: device_hwid(a.hwid)
        proxies=None if a.direct_only else load_nodes(a.core,a.hwid,a.user_agent)[0]
        if proxies is None or not a.filter:
            selected=None
        else:
            node_names=proxies.get("nodes",[]) if a.core=="xray" else [x["name"] for x in proxies]
            selected={n for n in node_names if a.filter.casefold() in n.casefold()}
        benchmark(a,proxies,selected)
    except (Exception,KeyboardInterrupt) as e:
        print("Ошибка тестирования:",type(e).__name__,file=sys.stderr)
        raise SystemExit(1)

if __name__=="__main__":
    main()
