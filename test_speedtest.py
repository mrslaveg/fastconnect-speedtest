import argparse
import csv
import pathlib
import tempfile
import unittest
import contextlib
import io
import json
import urllib.parse
import hashlib
import os
import shutil
import subprocess
import zipfile
from unittest.mock import patch
from email.message import Message
from urllib.error import HTTPError
import speedtest as s

def vless_outbound(tag, address, transport="raw"):
    outbound={"protocol":"vless","tag":tag,"settings":{"vnext":[{"address":address,"port":443,"users":[{"id":"uuid-test","encryption":"none"}]}]},"streamSettings":{"network":transport,"security":"reality","realitySettings":{"serverName":"cover.invalid","publicKey":"public-test","shortId":"01"}}}
    return outbound

class SpeedTestTests(unittest.TestCase):
    def test_selection_default_all(self):
        nodes=[{"name":"A"},{"name":"B"}]
        with patch("builtins.input",return_value=""):
            self.assertEqual(s.select_nodes(nodes),{"A","B"})

    def test_selection_specific(self):
        nodes=[{"name":"A"},{"name":"B"}]
        with patch("builtins.input",side_effect=["3","2"]):
            self.assertEqual(s.select_nodes(nodes),{"B"})

    def test_direct_without_mihomo_or_subscription(self):
        with tempfile.TemporaryDirectory() as d:
            output=pathlib.Path(d)/"result.csv"
            a=argparse.Namespace(**s.DEFAULTS,output=str(output),proxy_port=17890,api_port=19090,no_baseline=False,mihomo=None)
            a.rounds=1
            with patch.object(s,"get_mihomo",side_effect=AssertionError("Mihomo must not start")), patch.object(s,"load_nodes",side_effect=AssertionError("No subscription")), patch.object(s,"bench",return_value=(100.0,12.0,"")), patch.object(s.shutil,"which",return_value="/usr/bin/curl"):
                rows=s.benchmark(a)
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]["download_mbps"],100.0)
            with output.open(encoding="utf-8-sig") as f:
                self.assertEqual(next(csv.DictReader(f))["node"],"DIRECT before")
            with output.with_name("result_measurements.csv").open(encoding="utf-8-sig") as f:
                self.assertEqual(len(list(csv.DictReader(f))),2)

    def test_full_menu_uses_defaults(self):
        a=argparse.Namespace(**s.DEFAULTS,output=None,proxy_port=17890,api_port=19090,no_baseline=False,mihomo=None)
        a.rounds=9
        data={"format":"xray-json","config":{"outbounds":[{"protocol":"vless","tag":"A"}]},"nodes":["A"]}
        with patch("builtins.input",side_effect=["","1","2","1","0"]), patch("getpass.getpass",return_value="https://example.invalid/sub"), patch("sys.stdin.isatty",return_value=True), patch.object(s,"load_nodes",return_value=(data,{})) as load, patch.object(s,"benchmark") as run:
            s.menu(a)
        self.assertEqual(load.call_count,1)
        self.assertEqual(run.call_args_list[0].args[0].rounds,3)
        self.assertEqual(run.call_args_list[1].args[0].rounds,1)
        self.assertIsNone(run.call_args_list[0].args[2])

    def test_device_hwid_is_stable_and_private(self):
        with tempfile.TemporaryDirectory() as d, patch.object(pathlib.Path,"home",return_value=pathlib.Path(d)):
            first=s.device_hwid()
            second=s.device_hwid()
            self.assertEqual(first,second)
            self.assertRegex(first,r"^fc-[A-Za-z0-9-]{20,60}$")
            self.assertEqual((pathlib.Path(d)/".local/share/fastconnect-speedtest/device-id").stat().st_mode & 0o777,0o600)

    def test_xray_json_subscription(self):
        data=s.parse_subscription(json.dumps({"outbounds":[vless_outbound("DE","de.invalid"),{"protocol":"freedom","tag":"direct"}]}).encode(),"xray")
        self.assertEqual(data["nodes"],["DE"])
        self.assertEqual(data["diagnostics"],{"configuration_count":1,"outbound_count":2,"proxy_outbound_count":1})

    def test_xray_downloader_uses_release_asset_digest(self):
        with tempfile.TemporaryDirectory() as d:
            root=pathlib.Path(d); fakebin=root/"bin"; fakebin.mkdir()
            archive=root/"xray.zip"
            with zipfile.ZipFile(archive,"w") as z: z.writestr("xray","#!/bin/sh\necho 'Xray test binary'\n")
            digest=hashlib.sha256(archive.read_bytes()).hexdigest()
            release=root/"release.json"
            release.write_text(json.dumps({"tag_name":"v26.11.9","draft":False,"prerelease":False,"assets":[{"name":"Xray-linux-64.zip","browser_download_url":"https://github.com/XTLS/Xray-core/releases/download/v26.11.9/Xray-linux-64.zip","digest":"sha256:"+digest}]}))
            curl=fakebin/"curl"
            curl.write_text("#!/usr/bin/env python3\nimport os,sys,shutil\na=sys.argv[1:]\nu=next(x for x in a if x.startswith('https://'))\nd=a[a.index('-o')+1]\ns=os.environ['FAKE_RELEASE_JSON'] if 'api.github.com' in u else os.environ['FAKE_XRAY_ARCHIVE']\nshutil.copyfile(s,d)\n")
            curl.chmod(0o700)
            uname=fakebin/"uname"
            uname.write_text("#!/bin/sh\n[ \"$1\" = -s ] && echo Linux || echo x86_64\n")
            uname.chmod(0o700)
            target=root/"xray-installed"
            env=os.environ.copy(); env.update(PATH=str(fakebin)+os.pathsep+env.get("PATH",""),FAKE_RELEASE_JSON=str(release),FAKE_XRAY_ARCHIVE=str(archive))
            run=subprocess.run(["bash",str(pathlib.Path(s.__file__).with_name("xray.sh")),str(target),"latest"],capture_output=True,text=True,env=env)
            self.assertEqual(run.returncode,0,run.stderr+run.stdout)
            self.assertTrue(target.is_file())
            self.assertIn("Xray test binary",run.stdout)

    def test_xray_json_array_of_complete_configs(self):
        configs=[
            {"remarks":"RU-1","outbounds":[vless_outbound("proxy","a.invalid"),{"protocol":"freedom","tag":"direct"}],"dns":{"servers":["1.1.1.1"]}},
            {"remarks":"EU-2","outbounds":[{"protocol":"trojan","tag":"proxy","settings":{"servers":[{"address":"b.invalid","port":443,"password":"secret-b"}]}}]},
        ]
        data=s.parse_subscription(json.dumps(configs).encode(),"xray","application/json")
        self.assertEqual(data["nodes"],["RU-1","EU-2"])
        self.assertEqual(data["diagnostics"]["configuration_count"],2)
        self.assertEqual(data["diagnostics"]["outbound_count"],3)
        self.assertEqual(data["configurations"]["RU-1"]["dns"],{"servers":["1.1.1.1"]})

    def test_selected_xray_config_is_loopback_only_and_fail_closed(self):
        configs=[{"remarks":"RU-1","api":{"tag":"api","services":["StatsService"]},"observatory":{"subjectSelector":["proxy"]},"outbounds":[vless_outbound("proxy","a.invalid"),{"protocol":"freedom","tag":"direct"}],"dns":{"queryStrategy":"UseIPv4"}}]
        data=s.parse_subscription(json.dumps(configs).encode(),"xray")
        isolated=s.isolate_xray_config(data["configurations"]["RU-1"],17890)
        self.assertEqual(len(isolated["outbounds"]),1)
        self.assertEqual(isolated["outbounds"][0]["protocol"],"vless")
        self.assertEqual(isolated["inbounds"][0]["listen"],"127.0.0.1")
        self.assertEqual(isolated["routing"]["rules"][0]["outboundTag"],"fc-selected")
        self.assertNotIn("dns",isolated)
        self.assertNotIn("api",isolated); self.assertNotIn("observatory",isolated); self.assertNotIn("remarks",isolated)
        with self.assertRaisesRegex(ValueError,"отсутствует proxy outbound"):
            s.isolate_xray_config({"outbounds":[{"protocol":"freedom","tag":"direct"}]},17890)

    def test_xray_startup_diagnostic_redacts_config_values(self):
        config={"outbounds":[{"protocol":"vless","settings":{"id":"12345678-1234-1234-1234-123456789012","password":"secret-password","address":"server.example","publicKey":"keyvalue"}}]}
        safe=s.sanitize_xray_diagnostic("failed id=12345678-1234-1234-1234-123456789012 host=server.example password=secret-password key=keyvalue",config)
        self.assertIn("failed",safe)
        for secret in ("12345678-1234-1234-1234-123456789012","server.example","secret-password","keyvalue"):
            self.assertNotIn(secret,safe)

    def test_plain_share_uri_list(self):
        body=b"vless://11111111-2222-3333-4444-555555555555@a.invalid:443?security=reality&type=raw#RU-1\ntrojan://password@b.invalid:443?security=tls#EU-2\n"
        data=s.parse_subscription(body,"xray","text/plain")
        self.assertEqual(data["format"],"xray-share-uri-list")
        self.assertEqual(data["nodes"],["RU-1","EU-2"])

    def test_vless_reality_raw_transport_and_encryption_options(self):
        uri="vless://11111111-2222-3333-4444-555555555555@host.invalid:443?security=reality&sni=cover.invalid&fp=chrome&pbk=public&sid=01&type=raw&headerType=http&host=front.invalid&path=%2Fraw&flow=xtls-rprx-vision&encryption=none&packetEncoding=xudp#RAW"
        outbound=s.xray_share_uri(uri)
        self.assertEqual(outbound["settings"]["vnext"][0]["users"][0]["flow"],"xtls-rprx-vision")
        self.assertEqual(outbound["settings"]["vnext"][0]["users"][0]["packetEncoding"],"xudp")
        self.assertEqual(outbound["streamSettings"]["network"],"raw")
        self.assertEqual(outbound["streamSettings"]["rawSettings"]["header"]["request"]["path"],["/raw"])
        self.assertEqual(outbound["streamSettings"]["realitySettings"]["publicKey"],"public")

    def test_vless_reality_xhttp_preserves_extra_transport_settings(self):
        extra=urllib.parse.quote(json.dumps({"xPaddingBytes":"100-200","xmux":{"maxConcurrency":"4-8"}}),safe="")
        uri=f"vless://11111111-2222-3333-4444-555555555555@host.invalid:443?security=reality&sni=cover.invalid&pbk=public&sid=01&type=xhttp&mode=packet-up&path=%2Fapi&host=front.invalid&extra={extra}#XHTTP"
        outbound=s.xray_share_uri(uri)
        xhttp=outbound["streamSettings"]["xhttpSettings"]
        self.assertEqual(xhttp["path"],"/api")
        self.assertEqual(xhttp["mode"],"packet-up")
        self.assertEqual(xhttp["extra"]["xPaddingBytes"],"100-200")
        self.assertEqual(xhttp["extra"]["xmux"]["maxConcurrency"],"4-8")

    def test_invalid_xhttp_extra_is_reported_without_echoing_uri(self):
        uri="vless://11111111-2222-3333-4444-555555555555@host.invalid:443?security=reality&type=xhttp&extra=%7Bbroken#node"
        with self.assertRaisesRegex(ValueError,"некорректный JSON параметра extra") as caught:
            s.xray_share_uri(uri)
        self.assertNotIn("11111111",str(caught.exception))

    def test_xray_base64_subscription(self):
        body=__import__("base64").b64encode(b"vless://11111111-2222-3333-4444-555555555555@example.org:443?security=reality&sni=example.com&pbk=key&sid=abc&type=tcp#FastConnect%20DE")
        data=s.parse_subscription(body,"xray")
        self.assertEqual(data["nodes"],["FastConnect DE"])
        self.assertEqual(data["configurations"]["FastConnect DE"]["outbounds"][0]["streamSettings"]["security"],"reality")

    def test_subscription_request_sends_stable_hwid_headers(self):
        response=unittest.mock.MagicMock()
        response.__enter__.return_value=response
        response.read.return_value=b"body"
        response.headers=Message()
        with patch.object(s.OPENER,"open",return_value=response) as opened:
            raw,_=s.fetch_subscription("https://example.invalid/sub","xray","fc-0123456789ABCDEFGHIJKLMN")
        self.assertEqual(raw,b"body")
        headers=opened.call_args.args[0].header_items()
        self.assertIn(("X-hwid","fc-0123456789ABCDEFGHIJKLMN"),headers)
        self.assertTrue(any(name.lower()=="x-device-os" and value=="Linux" for name,value in headers))

    def test_mihomo_uses_legacy_ssclash_user_agent(self):
        response=unittest.mock.MagicMock(); response.__enter__.return_value=response
        response.read.return_value=b"proxies: []\n"; response.headers=Message(); response.status=200
        with patch.object(s.OPENER,"open",return_value=response) as opened:
            s.fetch_subscription("https://example.invalid/sub","mihomo","fc-0123456789ABCDEFGHIJKLMN")
        self.assertTrue(any(k.lower()=="user-agent" and v=="SSClash" for k,v in opened.call_args.args[0].header_items()))

    def test_parse_diagnostic_reports_format_counts_without_payload(self):
        raw=json.dumps([{"remarks":"visible-node","outbounds":[vless_outbound("proxy","node.invalid")] }]).encode()
        info=s.response_diagnostics(raw,"xray","application/json")
        line=s.diagnostic_line({"http_status":200,"content_type":"application/json","size_bytes":len(raw)},info)
        self.assertIn("HTTP 200",line); self.assertIn("root=array",line); self.assertIn("configs=1",line); self.assertIn("outbounds=1",line)
        self.assertNotIn("visible-node",line); self.assertNotIn("do-not-show",line)

    def test_load_nodes_prints_safe_response_diagnostic(self):
        raw=json.dumps([{"remarks":"FastConnect RU","outbounds":[vless_outbound("proxy","node.invalid")] }]).encode()
        meta={"http_status":200,"content_type":"application/json","size_bytes":len(raw),"headers":{}}
        output=io.StringIO()
        with patch.object(s,"fetch_subscription",return_value=(raw,meta)), contextlib.redirect_stdout(output):
            data,_=s.load_nodes("xray",url="https://hidden.invalid/secret")
        line=output.getvalue()
        self.assertIn("HTTP 200",line); self.assertIn("Content-Type=application/json",line); self.assertIn("root=array",line)
        self.assertNotIn("hidden.invalid",line); self.assertNotIn("not-for-output",line)
        self.assertEqual(data["nodes"],["FastConnect RU"])

    def test_xray_balancer_expands_fifteen_servers(self):
        servers=[vless_outbound(f"eu-node-{i:02d}",f"node-{i}.example",transport="raw" if i%2 else "xhttp") for i in range(1,16)]
        config={"remarks":"🇪🇺Самый быстрый 🚀","outbounds":servers+[{"protocol":"freedom","tag":"DIRECT"},{"protocol":"blackhole","tag":"BLOCK"},{"protocol":"dns","tag":"DNS"},{"protocol":"selector","tag":"служебный selector","settings":{"outbounds":["eu-node-"]}}],"routing":{"balancers":[{"tag":"fastest","selector":["eu-node-"],"fallbackTag":"eu-node-01","strategy":{"type":"leastPing"}}]},"observatory":{"subjectSelector":["eu-node-"]},"burstObservatory":{"subjectSelector":["eu-node-"]}}
        data=s.parse_subscription(json.dumps([config]).encode(),"xray")
        memberships=s.xray_balancer_memberships(config,servers)
        self.assertTrue(all("fastest" in memberships[f"eu-node-{i:02d}"] for i in range(1,16)))
        self.assertIn("fastest (fallback)",memberships["eu-node-01"])
        self.assertEqual(len(data["nodes"]),15)
        self.assertEqual(data["diagnostics"]["proxy_outbound_count"],15)
        self.assertTrue(all("Самый быстрый" in name and "eu-node-" in name for name in data["nodes"]))
        self.assertEqual(len({name for name in data["nodes"]}),15)
        for name,cfg in data["configurations"].items():
            isolated=s.isolate_xray_config(cfg,17890)
            self.assertEqual(len(isolated["outbounds"]),1)
            self.assertEqual(isolated["outbounds"][0]["settings"]["vnext"][0]["address"],f"node-{int(name.rsplit('-',1)[1]):d}.example")
            self.assertNotIn("observatory",isolated)
            self.assertNotIn("burstObservatory",isolated)

    def test_xray_deduplicates_same_connection_but_keeps_distinct_transports(self):
        one=vless_outbound("node-a","same.invalid","raw")
        duplicate=vless_outbound("node-b","same.invalid","raw")
        alternate=vless_outbound("node-c","same.invalid","xhttp")
        data=s.parse_subscription(json.dumps([{"remarks":"A","outbounds":[one,duplicate,alternate]}]).encode(),"xray")
        self.assertEqual(len(data["nodes"]),2)
        self.assertEqual(data["nodes"],["A — node-a","A — node-c"])

    def test_parse_failure_includes_reason_without_body_secrets(self):
        secret="11111111-2222-3333-4444-555555555555"
        raw=("{\"private\":\""+secret+"\", broken").encode()
        with self.assertRaises(ValueError) as caught: s.parse_subscription(raw,"xray","application/json")
        self.assertIn("JSON syntax error",str(caught.exception))
        self.assertNotIn(secret,str(caught.exception))

    def test_device_limit_error_does_not_echo_subscription_url(self):
        headers=Message(); headers["x-hwid-max-devices-reached"]="true"
        error=HTTPError("https://secret.invalid/user-secret","404","not found",headers,None)
        with patch.object(s.OPENER,"open",side_effect=error):
            with self.assertRaisesRegex(ValueError,"достигнут лимит HWID") as caught:
                s.fetch_subscription("https://secret.invalid/user-secret","xray","fc-0123456789ABCDEFGHIJKLMN")
        self.assertNotIn("secret.invalid",str(caught.exception))

    def test_mihomo_subscription_yaml(self):
        data=s.parse_subscription(b"proxies:\n  - name: node-1\n    type: vless\n    server: example.org\n    port: 443\n  - name: choose\n    type: url-test\n    proxies: [node-1]\n","mihomo")
        self.assertEqual([x["name"] for x in data],["node-1"])

    def test_invalid_mihomo_yaml_reports_location(self):
        with self.assertRaisesRegex(ValueError,"ошибка YAML \\(строка"):
            s.parse_subscription(b"proxies:\n - bad: [unterminated\n","mihomo","application/yaml")

    def test_menu_can_select_mihomo(self):
        a=argparse.Namespace(**s.DEFAULTS,output=None,proxy_port=17890,api_port=19090,no_baseline=False,mihomo=None)
        with patch("builtins.input",side_effect=["1","2","0"]), patch("getpass.getpass",return_value="https://example.invalid/sub"), patch("sys.stdin.isatty",return_value=True), patch.object(s,"load_nodes",return_value=([{"name":"node-1","type":"vless"}],{})) as load, patch.object(s,"benchmark") as run:
            s.menu(a)
        self.assertEqual(load.call_args.args[0],"mihomo")
        self.assertEqual(run.call_args.args[0].core,"mihomo")
        self.assertEqual(run.call_args.args[1][0]["name"],"node-1")

    def test_incomplete_download_is_not_speed(self):
        a=argparse.Namespace(download_mb=10,upload_mb=20,timeout=10,proxy_port=17890)
        result=type("R",(),{"returncode":0,"stdout":"200 1000000 0 1234 0 0.1","stderr":""})()
        with patch.object(s.subprocess,"run",return_value=result):
            value,_,error=s.bench(a,False,False,"/tmp/no-upload")
        self.assertIsNone(value)
        self.assertIn("partial_transfer",error)

    def test_cloudflare_token_is_not_in_argv_or_child_environment(self):
        a=argparse.Namespace(download_mb=1,upload_mb=1,timeout=10,proxy_port=17890)
        result=type("R",(),{"returncode":0,"stdout":"200 1000000 0 1234 0 0.1","stderr":""})()
        with patch.dict("os.environ",{"CLOUDFLARE_SPEEDTEST_TOKEN":"opaque-token"}), patch.object(s.subprocess,"run",return_value=result) as run:
            value,_,error=s.bench(a,False,False,"/tmp/no-upload")
        args=run.call_args.args[0]
        self.assertIsNotNone(value)
        self.assertEqual(error,"")
        self.assertNotIn("opaque-token",str(args))
        self.assertNotIn("opaque-token",str(run.call_args.kwargs["env"]))
        self.assertIn("opaque-token",run.call_args.kwargs["input"])

    def test_error_classification(self):
        self.assertEqual(s.error_type("curl=28, HTTP=100",True),"timeout_with_interim_http_response")
        self.assertEqual(s.error_type("curl=56"),"receive_or_connection_error")

if __name__=="__main__":
    unittest.main()
