import argparse
import csv
import pathlib
import tempfile
import unittest
from unittest.mock import patch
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
                self.assertEqual(next(csv.DictReader(f))["node"],"DIRECT baseline")
            with output.with_name("result_measurements.csv").open(encoding="utf-8-sig") as f:
                self.assertEqual(len(list(csv.DictReader(f))),2)

    def test_full_menu_uses_defaults(self):
        a=argparse.Namespace(**s.DEFAULTS,output=None,proxy_port=17890,api_port=19090,no_baseline=False,mihomo=None)
        a.rounds=9
        with patch("builtins.input",side_effect=["","2","0"]), patch.object(s,"load_nodes",return_value=[{"name":"A"}]) as load, patch.object(s,"benchmark") as run:
            s.menu(a)
        self.assertEqual(load.call_count,1)
        self.assertEqual(run.call_args_list[0].args[0].rounds,3)
        self.assertEqual(run.call_args_list[1].args[0].rounds,1)
        self.assertIsNone(run.call_args_list[0].args[2])

    def test_error_classification(self):
        self.assertEqual(s.error_type("curl=28, HTTP=100",True),"timeout_with_interim_http_response")
        self.assertEqual(s.error_type("curl=56"),"receive_or_connection_error")

if __name__=="__main__":
    unittest.main()
