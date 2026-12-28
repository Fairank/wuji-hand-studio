"""Synthetic December checks, including an incomplete checkup with usable results."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from doctor import Doctor, doctor_args, sdk_command
from doctor_report import flatten_report


def report():
    return dict(item="device", device="all", verdict="fail",
                summary=dict(label="Failed", message="Review device", next_action="Check cable"),
                checks=[
                    dict(id="env_software", label="Software", status="skip", children=[
                        dict(id="sw_cli", label="CLI", status="pass", summary="2026.12.21"),
                        dict(id="sw_sdk", label="SDK", status="skip")]),
                    dict(label="wuji_hand_2: DEMO", status="fail", children=[
                        dict(label="Stream", status="fail", fix="Check link"),
                        dict(label="unavailable")])])


class DecemberReportTests(unittest.TestCase):
    def test_wsl_diagnostics_resolve_the_verified_cli_and_controller_python_together(self):
        config = dict(mode="wsl", python="/opt/hand-workbench-venv/bin/python", cli="/usr/local/bin/wuji")
        root = "/opt/hand-workbench/components/cli/versions/"
        base = "PATH=/opt/hand-workbench-venv/bin:/usr/local/bin:/usr/bin:/bin"
        for version in ("2026.12.7", "2026.12.21"):
            binary = root + version + "/wuji"
            selected = dict(mode="wsl", validated=True, version=version, binary=binary)
            with patch("official_cli.selected", return_value={"current": selected}):
                args = doctor_args(config, "diagnose", "DEMO")
                self.assertEqual(args[0], binary)
                for command in (args, [binary, "--json", "logs", "export"]):
                    env = sdk_command(config, command)
                    self.assertEqual(env[1], "PATH=" + root + version + ":" + base[5:])
                    self.assertEqual(env[2:], command)
                    for default in ("python3", ""):
                        self.assertEqual(sdk_command(dict(config, python=default), command), env)
        for other in ("/usr/local/bin/wuji", "/custom/bin/wuji", root + "2026.12.21/../wuji",
                      root + "2026.12.21:/tmp/wuji", "wuji"):
            self.assertEqual(sdk_command(config,[other,"--version"])[1], base)
            self.assertEqual(sdk_command(dict(config, python="python3"), [other, "--version"]),
                             [other, "--version"])
        self.assertEqual(sdk_command(dict(config,mode="ssh"),[binary,"--version"])[1],base)
        self.assertEqual(sdk_command(dict(config, python="custom"), [binary]), [binary])
        self.assertIn(":/custom/bin:", sdk_command(dict(config, python="/custom/bin/python"), [binary])[1])

    def test_quick_check_uses_native_host_only_and_drops_late_or_invalid_results(self):
        from doctor import native_host_check
        cli = dict(version="2026.12.21", binary="verified-wuji.exe", binary_sha256="A")
        output = dict(item="host", device="all", verdict="warn",
                      checks=[dict(label="Network", status="warn", summary="Multiple adapters")])
        with patch("doctor.load_config", return_value=dict(mode="wsl")), \
                patch("official_device_discovery.use_native", return_value=True), \
                patch("native_cli.current_info", return_value=cli) as current, \
                patch("doctor.local_run", return_value=(0, json.dumps(output), "")) as run:
            self.assertEqual(native_host_check(), {"version": cli["version"], "verdict": "warn"})
            run.assert_called_once_with([cli["binary"], "system", "check", "--json"], timeout=10)
            run.return_value = 1, json.dumps(output), ""
            self.assertIsNone(native_host_check())
            run.return_value = 0, json.dumps(report()), ""
            self.assertIsNone(native_host_check())
            for bad in (dict(checks=[None]),dict(devices=[]),dict(error={"code": 4}),
                        dict(checks=[dict(label="Bad",status="fail")]),dict(checks=[{}])):
                run.return_value = 0, json.dumps({**output, "verdict":"pass", **bad}), ""
                self.assertIsNone(native_host_check())
            run.return_value = 0, json.dumps(output), ""
            current.side_effect = [cli, dict(cli, binary_sha256="B")]
            self.assertIsNone(native_host_check())
            current.side_effect = [dict(cli, version="2026.11.23")]
            run.reset_mock()
            self.assertIsNone(native_host_check())
            run.assert_not_called()
        with patch("official_device_discovery.use_native", return_value=False), \
                patch("doctor.load_config", return_value=dict(mode="ssh")), patch("doctor.local_run") as run:
            self.assertIsNone(native_host_check())
            run.assert_not_called()

    def test_separate_device_and_environment_without_treating_scope_as_array(self):
        doc = report()
        rows = flatten_report(doc)
        self.assertEqual([(r["section"], r["depth"], r["status"]) for r in rows],
                         [("env", 0, "skip"), ("env", 1, "pass"), ("env", 1, "skip"),
                          ("device", 0, "fail"), ("device", 1, "fail"), ("device", 1, "unknown")])
        self.assertEqual(rows[4]["tip"], "Check link")
        self.assertEqual(doc, report())
        doc.update(item="host", checks=[dict(id="unfamiliar", status="warn")])
        self.assertEqual(flatten_report(doc)[0]["section"], "env")

    def test_bad_or_mixed_report_cannot_report_success(self):
        for bad in (dict(checks=""), dict(checks=[None]), dict(checks=[dict(children={})]),
                    dict(device=[]), dict(env=[dict(status="pass")])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                flatten_report({**report(), **bad})

    def test_real_consumer_preserves_nonzero_status_and_official_output(self):
        raw = json.dumps(report(), indent=2) + "\n"
        with tempfile.TemporaryDirectory() as folder, patch("doctor.DATA", Path(folder)), \
                patch("doctor.local_run", return_value=(3, raw, "progress")) as run:
            config = dict(mode="local", cli="/example/wuji")
            args = doctor_args(config, "diagnose", "DEMO")
            doctor = Doctor()
            doctor.work(config, args, "diagnose")
            run.assert_called_once_with(["/example/wuji", "doctor", "--json", "--sn", "DEMO"])
            result = doctor.snapshot()["report"]
            self.assertEqual(result["stdout"], raw)
            self.assertEqual(result["exit_code"], 3)
            self.assertEqual(result["official"], report())
            self.assertEqual(result["counts"]["unknown_count"], 1)
            self.assertFalse(result["motor_commands_sent"])
            self.assertEqual(Doctor().snapshot()["report_id"], doctor.snapshot()["report_id"])
