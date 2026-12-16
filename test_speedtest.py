import argparse
import csv
import pathlib
import tempfile
import unittest
from unittest.mock import patch
from email.message import Message
from urllib.error import HTTPError
import speedtest as s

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
        data=s.parse_subscription(b'{"outbounds":[{"protocol":"vless","tag":"DE"},{"protocol":"freedom","tag":"direct"}]}',"xray")
        self.assertEqual(data["nodes"],["DE"])

    def test_xray_base64_subscription(self):
        body=__import__("base64").b64encode(b"vless://11111111-2222-3333-4444-555555555555@example.org:443?security=reality&sni=example.com&pbk=key&sid=abc&type=tcp#FastConnect%20DE")
        data=s.parse_subscription(body,"xray")
        self.assertEqual(data["nodes"],["FastConnect DE"])
        self.assertEqual(data["config"]["outbounds"][0]["streamSettings"]["security"],"reality")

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
