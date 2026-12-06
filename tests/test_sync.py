import configparser
import contextlib
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import sync


class SettingsTests(unittest.TestCase):
    def test_reads_literal_subscription_url_and_environment_override(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = Path(directory) / "sync.local.ini"
            url = "https://example.com/sub?token=fake%2Btoken&a=x#value"
            settings.write_text(f"[subscription]\nurl = {url}\nuser_agent = default-agent\n")
            with patch.dict(os.environ, {"SUBSCRIPTION_USER_AGENT": "custom-agent"}, clear=True):
                self.assertEqual(sync.load_settings(settings), (url, "custom-agent", "", ""))


class DockerTests(unittest.TestCase):
    def test_macos_converts_only_nodes_and_builds_native_clash_profile(self):
        url = "https://example.com/sub?token=fake-secret"
        subscription = b"sample subscription"
        nodes = "proxies:\n  - name: demo\n"
        events = []

        def fetch(req, label, **kwargs):
            self.assertEqual(req.full_url, url)
            self.assertEqual(req.get_header("User-agent"), "clash.meta")
            events.append("fetch")
            return subscription

        def docker_run(command, **kwargs):
            self.assertNotIn("GIST_TOKEN", kwargs["env"])
            self.assertNotIn("SUBSCRIPTION_URL", kwargs["env"])
            self.assertNotIn("fake-secret", " ".join(command))
            events.append(command[1])
            if command[1] == "pull":
                self.assertEqual(command, ["docker", "pull", sync.DOCKER_IMAGE])
                return subprocess.CompletedProcess(command, 0, b"", b"")
            mount = command[command.index("--mount") + 1]
            base = Path(mount.split(",")[1].removeprefix("source="))
            self.assertIn("--rm", command)
            self.assertNotIn("--publish", command)
            self.assertNotIn("--platform", command)
            self.assertEqual(command[-6:], ["--entrypoint", "/usr/bin/subconverter",
                                           sync.DOCKER_IMAGE, "-f", "/job/pref.ini", "-g"])
            self.assertEqual({path.name for path in base.iterdir()}, {"base", "generate.ini", "pref.ini"})
            self.assertEqual([path.name for path in (base / "base").iterdir()], ["nodes.ini"])
            prefs = configparser.ConfigParser(interpolation=None)
            prefs.read(base / "pref.ini", encoding="utf-8")
            self.assertEqual(prefs["common"]["default_external_config"], "base/nodes.ini")
            self.assertFalse(prefs.getboolean("ruleset", "enabled"))
            settings = configparser.ConfigParser(interpolation=None)
            settings.read(base / "base/nodes.ini", encoding="utf-8")
            self.assertFalse(settings.getboolean("custom", "enable_rule_generator"))
            job = (base / "generate.ini").read_text()
            tasks = configparser.ConfigParser(interpolation=None)
            tasks.read_string(job)
            self.assertEqual(tasks.sections(), ["clash"])
            self.assertEqual(dict(tasks["clash"]), {
                "path": "clash-nodes.yaml",
                "target": "clash",
                "url": "data:text/plain;base64,c2FtcGxlIHN1YnNjcmlwdGlvbg==",
                "expand": "true",
                "list": "true",
            })
            self.assertNotIn(url, job)
            (base / "clash-nodes.yaml").write_text(nodes, encoding="utf-8")
            return subprocess.CompletedProcess(command, 0, b"", b"")

        with (patch.object(sync.sys, "platform", "darwin"),
              patch.object(sync.sys, "argv", ["sync.py", "--local-only"]),
              patch.dict(os.environ, {"SUBSCRIPTION_URL": url, "GIST_TOKEN": "fake-token"}, clear=True),
              patch.object(sync, "load_settings", return_value=(url, "clash.meta", "", "fake-token")),
              patch.object(sync.os, "umask"), patch.object(sync.shutil, "which", return_value="/bin/docker"),
              patch.object(sync, "download_release") as linux_download,
              patch.object(sync, "request", side_effect=fetch),
              patch.object(sync.subprocess, "run", side_effect=docker_run),
              patch.object(sync, "save_local") as save, patch.object(sync, "sync_gist") as gist,
              contextlib.redirect_stdout(io.StringIO())):
            sync.main()
        self.assertEqual(events, ["fetch", "pull", "run"])
        save.assert_called_once()
        profile = save.call_args.args[0]
        template = (sync.ROOT / "config/base/proxy-rule-clash.yml").read_text(encoding="utf-8")
        self.assertEqual(profile, template.rstrip() + "\n\n" + nodes)
        self.assertIn("\nrule-providers:\n", profile)
        self.assertIn('"RULE-SET,OpenAi,💬 Ai平台"', profile)
        self.assertIn('"MATCH,🐟 漏网之鱼"', profile)
        linux_download.assert_not_called()
        gist.assert_not_called()

    def test_stops_docker_container_on_timeout(self):
        run = Mock(side_effect=[subprocess.TimeoutExpired("docker", 240), None])
        with patch.object(sync.subprocess, "run", run), self.assertRaises(subprocess.TimeoutExpired):
            sync.run_docker(Path("/tmp/proxy-rule-test/job"))
        self.assertEqual(run.call_args.args[0], ["docker", "rm", "-f", "proxy-rule-test"])


class GistTests(unittest.TestCase):
    def setUp(self):
        self.content = "proxies:\n  - name: demo\n"
        self.response = {"id": "abcdef", "owner": {"login": "example"}}

    @patch.object(sync, "github_json")
    def test_create_secret_gist(self, github):
        github.return_value = self.response
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            sync.sync_gist(self.content, "", "example-token")
        args, kwargs = github.call_args
        self.assertEqual(args[0], "/gists")
        self.assertEqual(kwargs["method"], "POST")
        self.assertIs(kwargs["payload"]["public"], False)
        self.assertEqual(kwargs["payload"]["files"], {"clash.yaml": {"content": self.content}})
        self.assertIn("https://gist.githubusercontent.com/example/abcdef/raw/clash.yaml", stdout.getvalue())
        self.assertNotIn("example-token", stdout.getvalue())

    @patch.object(sync, "github_json")
    def test_updates_only_managed_files(self, github):
        github.side_effect = [{"public": False, "files": {"unrelated.txt": {}}}, self.response]
        with contextlib.redirect_stdout(io.StringIO()):
            sync.sync_gist(self.content, "abcdef", "example-token")
        self.assertEqual(github.call_count, 2)
        args, kwargs = github.call_args
        self.assertEqual(args[0], "/gists/abcdef")
        self.assertEqual(kwargs["method"], "PATCH")
        self.assertEqual(kwargs["payload"]["files"], {"clash.yaml": {"content": self.content}})

    @patch.object(sync, "github_json", return_value={"public": True})
    def test_public_gist_is_not_modified(self, github):
        with self.assertRaises(sync.SyncError):
            sync.sync_gist(self.content, "abcdef", "example-token")
        github.assert_called_once()


if __name__ == "__main__":
    unittest.main()
