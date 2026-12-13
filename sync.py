#!/usr/bin/env python3
"""Generate a Clash profile with SubConverter-Extended and sync it to a Gist."""

import argparse
import base64
import configparser
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener, urlopen


ROOT = Path(__file__).resolve().parent
API = "https://api.github.com"
UPSTREAM = "Aethersailor/SubConverter-Extended"
DOCKER_IMAGE = "ghcr.io/aethersailor/subconverter-extended:latest"
CLASH_FILENAME = "clash.yaml"
CLASH_NODE_LIST = "clash-nodes.yaml"
ARCHITECTURES = {
    "x86_64": "amd64", "aarch64": "arm64", "arm64": "arm64",
    "armv7l": "armv7", "armv7": "armv7",
}


class SyncError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(req, label, *, limit=None, dest=None, opener=urlopen):
    try:
        with opener(req, timeout=60) as response:
            if dest is not None:
                with dest.open("wb") as output:
                    shutil.copyfileobj(response, output)
                return None
            data = response.read(limit + 1)
            if len(data) > limit:
                raise SyncError(f"{label}响应太大")
            return data
    except HTTPError as exc:
        raise SyncError(f"{label}失败（HTTP {exc.code}）") from None
    except (URLError, TimeoutError, ValueError):
        raise SyncError(f"{label}失败，请检查地址或网络") from None


def github_json(path, label, *, token=None, method="GET", payload=None):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "proxy-rule-sync"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if payload is not None:
        headers["Content-Type"] = "application/json"
    body = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    req = Request(API + path, data=body, headers=headers, method=method)
    data = request(req, label, limit=16 * 1024 * 1024, opener=build_opener(NoRedirect()).open)
    try:
        result = json.loads(data)
        if not isinstance(result, dict):
            raise ValueError
        return result
    except ValueError:
        raise SyncError(f"{label}返回了无效的 JSON") from None


def download_release(work, arch):
    release = github_json(f"/repos/{UPSTREAM}/releases/latest", "查询最新 Release")
    tag = release.get("tag_name", "")
    if not re.fullmatch(r"v[0-9]+(?:\.[0-9]+)+", tag):
        raise SyncError("上游 Release 版本号格式无法识别")
    name = f"SubConverter-Extended-{tag}-linux-{arch}.tar.gz"
    names = {item["name"] for item in release.get("assets", [])}
    if not {name, "SHA256SUMS"} <= names:
        raise SyncError(f"{tag} 缺少 {arch} 的 Linux 便携包或 SHA256SUMS")
    prefix = f"https://github.com/{UPSTREAM}/releases/download/{tag}/"
    print(f"下载 SubConverter-Extended {tag} ({arch})…", flush=True)
    checksums = request(prefix + "SHA256SUMS", "下载校验清单", limit=1024 * 1024)
    pattern = rb"^([a-fA-F0-9]{64})[ \t]+\*?" + re.escape(name.encode()) + rb"\r?$"
    expected = re.search(pattern, checksums, re.MULTILINE)
    if not expected:
        raise SyncError("校验清单没有目标下载包的 SHA-256")
    archive = work / name
    request(prefix + name, "下载 Linux 便携包", dest=archive)
    with archive.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    if digest != expected[1].decode().lower():
        raise SyncError("Linux 便携包 SHA-256 校验失败")
    with tarfile.open(archive, "r:gz") as package:
        package.extractall(work, filter="data")
    binaries = list(work.glob("*/subconverter"))
    if len(binaries) != 1:
        raise SyncError("Linux 便携包目录结构无法识别")
    return binaries[0].parent


def load_settings(path):
    settings = configparser.ConfigParser(interpolation=None)
    try:
        settings.read(path, encoding="utf-8")
    except (configparser.Error, UnicodeError):
        raise SyncError(f"无法解析本地配置 {path.name}") from None

    def get(env, section, key, default=""):
        return os.getenv(env, settings.get(section, key, fallback=default)).strip()

    subscriptions = {}
    url = get("SUBSCRIPTION_URL", "subscription", "url")
    agent = get("SUBSCRIPTION_USER_AGENT", "subscription", "user_agent", "clash.meta")
    if url:
        subscriptions[CLASH_FILENAME] = (url, agent)
    for section in settings.sections():
        if not section.startswith("subscription:"):
            continue
        name = section.removeprefix("subscription:")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", name):
            raise SyncError("机场名称仅支持 1 到 64 位英文字母、数字、下划线和短横线")
        filename = f"clash-{name.lower()}.yaml"
        if filename in subscriptions:
            raise SyncError(f"机场名称重复：{name}（忽略大小写）")
        subscriptions[filename] = (
            settings.get(section, "url", fallback="").strip(),
            settings.get(section, "user_agent", fallback="clash.meta").strip(),
        )
    if not subscriptions:
        raise SyncError("请设置 [subscription]、[subscription:名称] 或 SUBSCRIPTION_URL")
    for filename, (url, _) in subscriptions.items():
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise SyncError(f"{filename} 需要有效的 HTTP(S) 订阅地址")
    return (
        subscriptions,
        get("GIST_ID", "gist", "id"),
        get("GIST_TOKEN", "gist", "token"),
    )


def converter_env():
    return {k: v for k, v in os.environ.items() if k not in {"GIST_TOKEN", "SUBSCRIPTION_URL"}}


def pull_docker_image():
    print(f"拉取 SubConverter-Extended 官方镜像 {DOCKER_IMAGE}…", flush=True)
    try:
        result = subprocess.run(["docker", "pull", DOCKER_IMAGE], env=converter_env(),
                                capture_output=True, timeout=600)
    except subprocess.TimeoutExpired:
        raise SyncError("拉取 Docker 镜像超时，请检查 GitHub Container Registry 连接") from None
    if result.returncode:
        raise SyncError("拉取 Docker 镜像失败，请确认 Docker Desktop 已启动且能访问 ghcr.io")


def run_docker(base):
    env = converter_env()
    container = base.parent.name  # Unique name from the private temporary directory.
    command = ["docker", "run", "--rm", "--pull=never", "--name", container,
               "--user", f"{os.getuid()}:{os.getgid()}",
               "--mount", f"type=bind,source={base.resolve()},target=/job",
               "--workdir", "/job", "--entrypoint", "/usr/bin/subconverter",
               DOCKER_IMAGE, "-f", "/job/pref.ini", "-g"]
    try:
        result = subprocess.run(command, env=env, capture_output=True, timeout=240)
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        # Killing the Docker client alone can leave the container running.
        try:
            subprocess.run(["docker", "rm", "-f", container], env=env,
                           capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            pass
        raise
    if result.returncode in {125, 126, 127}:
        raise SyncError("Docker 无法启动转换，请确认 Docker Desktop 正在运行且允许共享 /private/tmp")
    return result


def run_linux(base):
    portable = base.parent
    # The portable start.sh does not pass -g through. Reuse its bundled glibc instead.
    lib_dirs = [path for path in (portable / "lib", portable / "lib64", portable / "usr/lib") if path.is_dir()]
    lib_dirs += [child for path in lib_dirs for child in path.iterdir() if child.is_dir()]
    loaders = sorted({path for directory in lib_dirs for path in directory.glob("ld-linux*.so.*")})
    if not loaders:
        raise SyncError("便携包中没有找到 glibc 加载器")
    command = [str(loaders[0]), "--library-path", ":".join(map(str, lib_dirs)),
               str(portable / "subconverter"), "-f", str(base / "pref.ini"), "-g"]
    return subprocess.run(command, cwd=portable, env=converter_env(), capture_output=True, timeout=240)


def generate(base, subscription, run_converter):
    resources = base / "base"
    resources.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "config/base/nodes.ini", resources / "nodes.ini")
    shutil.copyfile(ROOT / "config/pref.ini", base / "pref.ini")
    job = (ROOT / "config/generate.ini").read_text(encoding="utf-8")
    # Inline the downloaded subscription so the converter emits nodes, not an airport URL.
    data_uri = "data:text/plain;base64," + base64.b64encode(subscription).decode()
    job = job.replace("@SUBSCRIPTION@", data_uri)
    (base / "generate.ini").write_text(job, encoding="utf-8")
    print("正在转换 Clash 节点…", flush=True)
    path = base / CLASH_NODE_LIST
    path.unlink(missing_ok=True)  # Never reuse the previous subscription’s nodes.
    result = run_converter(base)
    if result.returncode:
        raise SyncError(f"SubConverter-Extended 转换失败（退出码 {result.returncode}）")
    if not path.is_file() or not path.stat().st_size:
        raise SyncError("未生成 Clash 节点列表，请检查订阅内容和协议兼容性")
    nodes = path.read_text(encoding="utf-8-sig").rstrip()
    if not re.match(r"proxies:[ \t]*\n[ \t]*- ", nodes):
        raise SyncError("Clash 节点列表没有可用节点，请检查协议兼容性")
    # Node-list mode emits a YAML mapping with a single top-level key, proxies.
    if any(line and not line.startswith((" ", "\t", "- ")) for line in nodes.split("\n")[1:]):
        raise SyncError("转换器返回的 Clash 节点列表包含意外的配置项")
    template = (ROOT / "config/base/proxy-rule-clash.yml").read_text(encoding="utf-8").rstrip()
    return f"{template}\n\n{nodes}\n"


def save_local(profiles):
    output = ROOT / "dist"
    output.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as temp:
        for filename, content in profiles.items():
            (Path(temp) / filename).write_text(content, encoding="utf-8")
        for filename in profiles:
            (Path(temp) / filename).replace(output / filename)


def sync_gist(profiles, gist_id, token):
    files = {name: {"content": content} for name, content in profiles.items()}
    if gist_id:
        path = f"/gists/{gist_id}"
        current = github_json(path, "读取 Gist", token=token)
        if current.get("public") is not False:
            raise SyncError("目标不是 secret Gist，未上传含节点凭据的配置")
        gist = github_json(path, "更新 Gist", token=token, method="PATCH", payload={"files": files})
    else:
        gist = github_json("/gists", "创建 Gist", token=token, method="POST",
                           payload={"public": False, "description": "Clash configuration", "files": files})
    gist_id = gist["id"]
    owner = gist["owner"]["login"]
    print(f"Gist ID = {gist_id}", flush=True)
    for filename in files:
        print(f"{filename}  https://gist.githubusercontent.com/{owner}/{gist_id}/raw/{filename}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--settings", type=Path, default=ROOT / "sync.local.ini", help="本地配置文件路径")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--local-only", action="store_true", help="只生成 dist/ 下的配置文件，不访问 Gist API")
    mode.add_argument("--create-gist", action="store_true", help="首次发布，创建一个 secret Gist")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        use_docker = sys.platform == "darwin"
        arch = ARCHITECTURES.get(platform.machine()) if sys.platform.startswith("linux") else None
        if not use_docker and not arch:
            raise SyncError("需要带 Docker 的 macOS，或 amd64、arm64、armv7 Linux")
        if use_docker and not shutil.which("docker"):
            raise SyncError("找不到 docker，请安装并启动 Docker Desktop")
        subscriptions, gist_id, token = load_settings(args.settings)
        if not args.local_only:
            if not token:
                raise SyncError("请配置 GIST_TOKEN 或 [gist] token，或使用 --local-only")
            if args.create_gist and gist_id:
                raise SyncError("已配置 Gist ID，直接运行脚本即可更新")
            if not args.create_gist and not re.fullmatch(r"[0-9a-fA-F]{1,64}", gist_id):
                raise SyncError("请配置有效的 Gist ID，首次创建请使用 --create-gist")
        profiles = {}
        # On macOS /private/tmp is shared by default with Docker Desktop.
        with tempfile.TemporaryDirectory(prefix="proxy-rule-", dir="/tmp" if use_docker else None) as temp:
            work = Path(temp)
            base = None
            for filename, (url, agent) in subscriptions.items():
                print(f"正在处理 {filename}…", flush=True)
                try:
                    subscription = request(Request(url, headers={"User-Agent": agent}), "读取机场订阅",
                                           limit=8 * 1024 * 1024)
                    if not subscription.strip() or subscription.lstrip().startswith(b"<"):
                        raise SyncError("机场返回了空内容或网页，请检查订阅地址和 User-Agent")
                    if base is None:
                        if use_docker:
                            pull_docker_image()
                            base = work / "job"
                        else:
                            base = download_release(work, arch) / "base"
                    profiles[filename] = generate(base, subscription, run_docker if use_docker else run_linux)
                except SyncError as exc:
                    raise SyncError(f"{filename}：{exc}") from exc
        save_local(profiles)
        for filename in profiles:
            print(f"已生成 dist/{filename}。", flush=True)
        if not args.local_only:
            sync_gist(profiles, gist_id, token)
    except SyncError as exc:
        parser.exit(1, f"错误：{exc}\n")
    except subprocess.TimeoutExpired:
        parser.exit(1, "错误：转换超时，请检查网络和规则源。\n")
    except (OSError, KeyError, ValueError, tarfile.TarError):
        parser.exit(1, "错误：网络、Release 包或本地文件无法读取或写入。\n")


if __name__ == "__main__":
    main()
