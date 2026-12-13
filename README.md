# proxy_rule

在 macOS 或 Linux 上生成 Clash/Mihomo 配置，并将生成的配置文件同步到 GitHub Gist。SubConverter-Extended 输出 `proxies` 节点列表，脚本将节点填入 [Clash 模板](config/base/proxy-rule-clash.yml)。

## 第一次运行

生成配置需要 Python 3.12+，并能访问 GitHub 和订阅服务器。导入后，Clash/Mihomo 客户端负责下载和更新 ACL4SSR 规则集。

- **macOS（Apple 芯片或 Intel）**：安装并启动 Docker Desktop。脚本在 Mac 本机拉取机场订阅，再把订阅内容交给一次性容器转换。脚本每次拉取官方 `ghcr.io/aethersailor/subconverter-extended:latest`，Docker 会自动选择适合本机的镜像架构。[Docker Desktop 安装](https://docs.docker.com/desktop/setup/install/mac-install/) · [上游镜像说明](https://github.com/Aethersailor/SubConverter-Extended/wiki/Docker-Deployment)
- **Linux（amd64、arm64 或 armv7）**：仍然下载最新正式版便携包并按上游 `SHA256SUMS` 校验，无需 Docker。[上游 Linux 发布说明](https://github.com/Aethersailor/SubConverter-Extended/wiki/Native-Deployment)

首次在本机配置时执行下面的命令。如果已经有 `sync.local.ini`，保留原文件，直接运行脚本。

```bash
install -m 600 sync.example.ini sync.local.ini
# 用本地编辑器填写 [subscription] 的 url。
./sync.py --local-only
```

将生成的 `dist/clash.yaml` 导入 Clash/Mihomo 客户端。策略组在模板的 `proxy-groups` 中维护，规则通过 `RULE-SET` 引用 `rule-providers`。每个规则集每 7 天更新一次，首次导入时客户端需要能访问规则源。地区组和手动切换组由 Mihomo 按节点名筛选和排序。 [Mihomo 规则集文档](https://wiki.metacubex.one/config/rule-providers/)

## 多个机场

在 `sync.local.ini` 中为每个机场添加一个命名区段，例如：

```ini
[subscription:hk]
url = https://example.com/hk
user_agent = clash.meta

[subscription:us]
url = https://example.com/us
```

运行 `./sync.py --local-only` 后，分别生成 `dist/clash-hk.yaml` 和 `dist/clash-us.yaml`。每份文件使用同一套规则，只包含对应机场的节点。名称支持 1 到 64 位英文字母、数字、短横线和下划线，文件名统一转为小写。每个机场的 `user_agent` 默认为 `clash.meta`。

原有的 `[subscription]` 可以保留，继续生成 `dist/clash.yaml`。只使用命名机场时，可以删除默认区段或留空其 `url`。`SUBSCRIPTION_URL` 和 `SUBSCRIPTION_USER_AGENT` 仅作用于默认机场。

任一机场下载或转换失败时，本次不会写入配置或更新 Gist。发布时所有配置会上传到同一个 Secret Gist，脚本逐个打印导入链接。删除或重命名机场后，旧文件需要在本地和 Gist 中手动清理。

## 发布到 Gist

1. 在 `sync.local.ini` 的 `[gist]` 中填写 `token`。可用拥有 **Gists (write)** 用户权限的 fine-grained PAT，或有 `gist` scope 的 classic PAT。[GitHub Gist API 权限](https://docs.github.com/en/rest/gists/gists)
2. **已有 secret Gist**，把链接末尾的 ID 填入 `[gist]` 的 `id`，执行 `./sync.py` 更新对应的配置文件。**没有 Gist**，则先留空 `id`，执行 `./sync.py --create-gist`，再将打印的 Gist ID 填回配置。之后直接执行 `./sync.py` 即可更新。
3. 使用脚本打印的对应机场的链接在客户端导入配置。更新 Gist 后，可以用相同链接重新拉取。

也可用环境变量 `SUBSCRIPTION_URL`、`SUBSCRIPTION_USER_AGENT`、`GIST_ID`、`GIST_TOKEN` 覆盖本地配置。如果机场根据 User-Agent 返回不同格式，可调整 `user_agent`。

`sync.local.ini` 和 `dist/` 已从 Git 忽略。订阅地址和 Token 请在本机填写，不要发到聊天或提交到仓库。**Secret Gist 不等于私有存储**，任何拿到链接的人都能读取配置中的节点和凭据，也可以查看 Gist 的历史版本。[GitHub 关于 Secret Gist 的说明](https://docs.github.com/en/get-started/writing-on-github/editing-and-sharing-content-with-gists/creating-gists)
