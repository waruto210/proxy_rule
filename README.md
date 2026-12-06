# proxy_rule

用 `default.ini` 维护分流规则和策略组，在 macOS 或 Linux 上生成 Quantumult X、Surge、Clash 配置，并同步到同一个 GitHub Gist。

## 第一次运行

需要 Python 3.12+，并能访问 GitHub、机场和 `default.ini` 中的规则源。

- **macOS（Apple 芯片或 Intel）**：安装并启动 Docker Desktop。脚本在 Mac 本机拉取机场订阅，再把订阅内容交给一次性容器转换。容器需要访问 `default.ini` 中的规则源，不监听端口，也不会收到机场订阅链接或 Gist Token。脚本每次拉取官方 `ghcr.io/aethersailor/subconverter-extended:latest`，Docker 会自动选择适合本机的镜像架构。[Docker Desktop 安装](https://docs.docker.com/desktop/setup/install/mac-install/) · [上游镜像说明](https://github.com/Aethersailor/SubConverter-Extended/wiki/Docker-Deployment)
- **Linux（amd64、arm64 或 armv7）**：仍然下载最新正式版便携包并按上游 `SHA256SUMS` 校验，无需 Docker。[上游 Linux 发布说明](https://github.com/Aethersailor/SubConverter-Extended/wiki/Native-Deployment)

首次在本机配置时执行下面的命令。如果已经有 `sync.local.ini`，保留原文件，直接运行脚本。

```bash
install -m 600 sync.example.ini sync.local.ini
# 用本地编辑器填写 [subscription] 的 url，必要时调整 [surge] 的 version。
./sync.py --local-only
```

先检查 `dist/quantumult-x.conf`、`dist/surge.conf` 和 `dist/clash.yaml`。脚本使用本地 `default.ini` 转换，不启动 Web 服务。节点会写入成品，不会把机场订阅链接交给客户端。Surge 的部分分流规则仍会直接引用 `default.ini` 中的规则源，不依赖转换机器。

## 发布到 Gist

1. 在 `sync.local.ini` 的 `[gist]` 中填写 `token`。可用拥有 **Gists (write)** 用户权限的 fine-grained PAT，或有 `gist` scope 的 classic PAT。[GitHub Gist API 权限](https://docs.github.com/en/rest/gists/gists)
2. **已有 secret Gist**，把链接末尾的 ID 填入 `[gist]` 的 `id`，执行 `./sync.py`。**没有 Gist**，则先留空 `id`，执行 `./sync.py --create-gist`，再将打印的 Gist ID 填回配置。之后直接执行 `./sync.py`，即可在原 Gist 中一起更新三个文件，同一 Gist 的其他文件不受影响。
3. 使用脚本打印的不带提交版本号的 Raw 链接在客户端导入配置。更新 Gist 后，可以用相同链接重新拉取。

也可用环境变量 `SUBSCRIPTION_URL`、`SUBSCRIPTION_USER_AGENT`、`SURGE_VERSION`、`GIST_ID`、`GIST_TOKEN` 覆盖本地配置。如果机场根据 User-Agent 返回不同格式，可调整 `user_agent`，优先选通用订阅。不同客户端支持的节点协议不同，不能保证三份配置包含完全相同的节点。

`sync.local.ini` 和 `dist/` 已从 Git 忽略。订阅地址和 Token 请在本机填写，不要发到聊天或提交到仓库。**Secret Gist 不等于私有存储**，任何拿到链接的人都能读取配置中的节点和凭据，也可以查看 Gist 的历史版本。[GitHub 关于 Secret Gist 的说明](https://docs.github.com/en/get-started/writing-on-github/editing-and-sharing-content-with-gists/creating-gists)
