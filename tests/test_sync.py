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
            settings.write_text(f"[subscription]\nurl = {url}\n[surge]\nversion = 4\n")
            with patch.dict(os.environ, {"SURGE_VERSION": "5"}, clear=True):
                self.assertEqual(sync.load_settings(settings), (url, "clash.meta", "5", "", ""))


class DockerTests(unittest.TestCase):
    def test_macos_fetches_subscription_on_host_and_generates_all_configs(self):
        url = "https://example.com/sub?token=fake-secret"
        subscription = b"sample subscription"
        outputs = {"quantumult-x.conf": "[server_local]\n", "surge.conf": "[Proxy]\n",
                   "clash.yaml": "proxies:\n  - name: demo\n"}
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
            self.assertTrue((base / "pref.ini").is_file())
            self.assertTrue((base / "base/default.ini").is_file())
            self.assertEqual(len(list((base / "base").glob("proxy-rule-*"))), 3)
            job = (base / "generate.ini").read_text()
            self.assertIn("url=data:text/plain;base64,c2FtcGxlIHN1YnNjcmlwdGlvbg==", job)
            self.assertIn("ver=5", job)
            self.assertNotIn(url, job)
            for filename, contents in outputs.items():
                (base / filename).write_text(contents)
            log = b"TARGET_NODE_GENERATION target=quanx input=1 emitted=1\n"
            log += b"TARGET_NODE_GENERATION target=surge input=1 emitted=1\n"
            return subprocess.CompletedProcess(command, 0, b"", log)

        with (patch.object(sync.sys, "platform", "darwin"),
              patch.object(sync.sys, "argv", ["sync.py", "--local-only"]),
              patch.dict(os.environ, {"SUBSCRIPTION_URL": url, "GIST_TOKEN": "fake-token"}, clear=True),
              patch.object(sync, "load_settings", return_value=(url, "clash.meta", "5", "", "fake-token")),
              patch.object(sync.os, "umask"), patch.object(sync.shutil, "which", return_value="/bin/docker"),
              patch.object(sync, "download_release") as linux_download,
              patch.object(sync, "request", side_effect=fetch),
              patch.object(sync.subprocess, "run", side_effect=docker_run),
              patch.object(sync, "save_local") as save, patch.object(sync, "sync_gist") as gist,
              contextlib.redirect_stdout(io.StringIO())):
            sync.main()
        self.assertEqual(events, ["fetch", "pull", "run"])
        save.assert_called_once_with(outputs)
        linux_download.assert_not_called()
        gist.assert_not_called()

    def test_stops_docker_container_on_timeout(self):
        run = Mock(side_effect=[subprocess.TimeoutExpired("docker", 240), None])
        with patch.object(sync.subprocess, "run", run), self.assertRaises(subprocess.TimeoutExpired):
            sync.run_docker(Path("/tmp/proxy-rule-test/job"))
        self.assertEqual(run.call_args.args[0], ["docker", "rm", "-f", "proxy-rule-test"])


class GistTests(unittest.TestCase):
    def setUp(self):
        self.configs = {name: f"content of {name}" for name in sync.OUTPUTS.values()}
        self.response = {"id": "abcdef", "owner": {"login": "example"}}

    @patch.object(sync, "github_json")
    def test_create_secret_gist(self, github):
        github.return_value = self.response
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            sync.sync_gist(self.configs, "", "example-token")
        args, kwargs = github.call_args
        self.assertEqual(args[0], "/gists")
        self.assertEqual(kwargs["method"], "POST")
        self.assertIs(kwargs["payload"]["public"], False)
        self.assertEqual(kwargs["payload"]["files"], {
            name: {"content": content} for name, content in self.configs.items()
        })
        self.assertIn("https://gist.githubusercontent.com/example/abcdef/raw/clash.yaml", stdout.getvalue())
        self.assertNotIn("example-token", stdout.getvalue())

    @patch.object(sync, "github_json")
    def test_updates_only_managed_files(self, github):
        github.side_effect = [{"public": False, "files": {"unrelated.txt": {}}}, self.response]
        with contextlib.redirect_stdout(io.StringIO()):
            sync.sync_gist(self.configs, "abcdef", "example-token")
        self.assertEqual(github.call_count, 2)
        args, kwargs = github.call_args
        self.assertEqual(args[0], "/gists/abcdef")
        self.assertEqual(kwargs["method"], "PATCH")
        self.assertEqual(set(kwargs["payload"]["files"]), set(self.configs))

    @patch.object(sync, "github_json", return_value={"public": True})
    def test_public_gist_is_not_modified(self, github):
        with self.assertRaises(sync.SyncError):
            sync.sync_gist(self.configs, "abcdef", "example-token")
        github.assert_called_once()


if __name__ == "__main__":
    unittest.main()
