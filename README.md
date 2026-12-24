# 如何构建 TSCode 镜像

## 方式一：GitHub Actions 流水线（推荐）

以下任一方式触发 `.github/workflows/build-docker-image.yml`：

- **自动**：`AI-Testing-Workbench/test-workbench-vscode` 的 `release.yml` 在 `main` 分支（或 `v*` tag）构建成功后，会自动调度本流水线，并传入对应的服务端构建 run id（详见下方“联动调度”）
- **手动**：推送 `main` 分支，或在 Actions 页面手动触发（可选填 `server_run_id` 指定服务端构建）

流水线执行：

1. 从 [`AI-Testing-Workbench/test-workbench-vscode`](https://github.com/AI-Testing-Workbench/test-workbench-vscode) 定位服务端构建（默认取 `release.yml` 在 `main` 分支最近一次成功构建，被调度时使用上游传入的 run id）
2. 下载其 `vscode-server-linux-x64` artifact
3. 下载本仓库 `vsix/` 目录下（可选）提交的插件，随镜像一并打包
4. 构建 `testagent/tscode-server:latest` 镜像
5. 通过 `docker save | gzip` 导出为 `tscode-server.tar.gz`，并上传到本次运行（`tscode-server-image` artifact，保留 7 天）供直接下载

### 首次使用需要配置

在两个仓库分别配置密钥：

**① 本仓库（tscode-server-docker）`Settings -> Secrets and variables -> Actions`：**

| 名称                    | 说明                                                                                                                                                                  |
| ----------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `TSCODE_ARTIFACT_PAT` | 用于跨仓库读取 Actions artifact 的 PAT，需对`AI-Testing-Workbench/test-workbench-vscode` 拥有 **Actions: Read** 权限（public 仓库拉取 artifact 同样需要鉴权） |

**② 上游仓库（test-workbench-vscode）`Settings -> Secrets and variables -> Actions`：**

| 名称                | 说明                                                                                                                                                                             |
| ------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `DOCKER_REPO_PAT` | 用于调度本流水线的 PAT，需对`AI-Testing-Workbench/tscode-server-docker` 拥有 **Workflow** 写入权限。未配置时上游不会调度本仓库（release 流水线不受影响，仅跳过调度步骤） |

### 联动调度

`test-workbench-vscode/.github/workflows/release.yml` 在 `build-linux` 成功后新增了 `trigger-docker-build` job，会通过 `workflow_dispatch`（携带 `server_run_id`）自动触发本仓库流水线，确保镜像与服务端构建一一对应，无需手动等待。

### 插件（vsix）打包

将需要打包的插件放入本仓库 `vsix/` 目录并提交（该目录已被 `.gitignore` 排除全局 `*.vsix` 规则之外），流水线会自动复制进构建上下文。若不需要打包插件，可以忽略此目录。

## 方式二：本地手动构建

1. 在根目录下放置名为 `vscode-server-linux-x64.tar.gz` 的 TSCode 服务端压缩包
2. (可选) 在根目录下直接放置额外需要打包的 `vsix` 插件
3. (可选) 如需离线内置 ripgrep，确保 `builtin/ripgrep-15.1.0-x86_64-unknown-linux-musl.tar.gz` 存在（Dockerfile 会将其解包安装，避免容器运行期联网下载）
4. 运行如下命令进行构建

```shell
docker build -t testagent/tscode-server:latest .
```

4. 运行如下命令导出镜像

```shell
docker save -o tscode-server.tar testagent/tscode-server:latest
$in="tscode-server.tar"; $out="$in.gz"; $src=[IO.File]::OpenRead($in); $dst=[IO.File]::Create($out); $gz=[IO.Compression.GZipStream]::new($dst,[IO.Compression.CompressionMode]::Compress); $src.CopyTo($gz); $gz.Dispose(); $dst.Dispose(); $src.Dispose()
```

## 容器启动时初始化 Git

`/root/.start.sh` 启动时会准备运行期 Git wrapper/helper，并从已有 `.git-extra` 恢复 Git 身份。云端模式下，`TESTAGENT_CLOUD_SKIP_GIT=1` 会跳过 Git `starting` 上报和 Git 初始化脚本，并继续启动 SSH；服务端负责 skip_git 创建流程的最终状态，后端重建保留已有 Git 状态。为 `0`、未设置或为空时，入口先上报 `starting`，仅在上报成功后将 `/root/.git-clone-v2.sh` 放入后台执行，不等待初始化结束；其他值会导致启动失败。若配置的 `/app/<repository>` 已存在，SSH 登录默认进入该目录，否则进入 `/app`。

初始化脚本不接收参数，从容器环境读取 `TESTAGENT_CLOUD_*` 配置；凭证 API 及其请求方式保持不变。初始化期间切换到 init credential helper；成功后切回 runtime helper、安装 Git 认证失败重试入口，并将后续 SSH 登录目录设为 clone 仓库目录。clone 失败只结束后台初始化脚本，不会停止 SSH、Chrome 或 VNC 服务，也不会恢复 runtime helper。根目录 `git-clone.sh` 仍作为旧插件占位入口打包，真实初始化逻辑位于 `git-clone-v2.sh`。

未跳过 Git 时，初始化状态的 `state/report` 请求使用 `/git/v2/{service_id}/...` 和 `X-Clone-Protocol: 3`，不回退旧协议；凭证接口继续使用 `/git/{service_id}/credential`。首次 `starting` 未获服务确认时不会启动后台初始化或 SSH；skip=1 不发送该请求，也不受该上报门控影响。兼容入口 `/root/.git-clone.sh` 成功退出不代表 Git 初始化成功。后台初始化输出写入容器日志。

容器默认启动 TestAgent 服务；创建容器时注入 `TESTAGENT_AUTO_START=0`（`false`/`no`/`off` 亦可）可跳过该启动步骤。

## 启动扩展脚本

将需要随容器启动的 Shell 脚本放入仓库根目录 `scripts/`。Docker 构建时会将它们复制到容器内 `/root/.scripts/`。启动时会在后台启动 `/root/.custom.sh` 后，逐个用 Bash 后台启动 `/root/.scripts/*.sh`，并将工作目录设为 `/root/.scripts/`；各扩展脚本并发运行，不等待 `custom.sh` 或其他扩展脚本结束。输出合并记录到容器内 `/root/.scripts.log`（权限 `0600`）。无 `.sh` 文件时会跳过。扩展脚本以 root 身份运行，只应放入可信且互不依赖的脚本。


## OpenSandbox Chrome 沙盒模式

镜像内置 Google Chrome 与 TigerVNC，供 OpenSandbox 提供带浏览器的沙盒（基座仍为 Ubuntu 24.04，未回退 Debian）。

- **Chrome**：官方 deb 安装的真 Chrome（Ubuntu apt 无 chromium 二进制包，仅有指向 snap 的过渡包）。Chrome ≥130 已停用 `--remote-debugging-address`，DevTools 固定只监听 `127.0.0.1:9222`；启动时用 `socat TCP-LISTEN:9922 TCP:127.0.0.1:9222` 暴露为 `0.0.0.0:9922`，容器外按 IP 访问。注意 Chrome 只接受 Host 为 IP 或 localhost，用域名访问会返回 `HTTP 500 Host header is specified and is not an IP address or localhost`
- **VNC**：`Xtigervnc :1`，无密码，端口 `5901`
- **noVNC**：`websockify --web=/usr/share/novnc 6080 localhost:5901`，端口 `6080`，供宿主机浏览器实时查看容器内 Chrome
- 启动脚本：`/chrome.sh`（对应仓库根目录 `chrome.sh`）

默认**不启动** Chrome。需要浏览器时，在创建容器/Sandbox 时注入环境变量 `TESTAGENT_ENABLE_CHROME=1`（`true`/`yes`/`on` 亦可），`/root/.start.sh` 检测到后会在后台拉起 VNC 与 Chrome，sshd 照常作为主进程运行；启动日志见容器内 `/tmp/vnc.log`、`/tmp/chrome.log`、`/tmp/socat.log`、`/tmp/novnc.log`。

容器内 SSH 服务监听 `2222`。接入 OpenSandbox 时参照 `examples/chrome`、`examples/desktop`，确保端口转发目标为容器端口 `2222`，并通过 execd 端点访问：

```text
SSH:      <endpoint>/proxy/2222
VNC:      <endpoint>/proxy/5901
DevTools: <endpoint>/proxy/9922/json
noVNC:    <endpoint>/proxy/6080/vnc.html?host=<execd_host>&port=<execd_port>&path=proxy/6080
```

例如 execd 端点为 `127.0.0.1:50365`，宿主机浏览器打开：
`http://127.0.0.1:50365/proxy/6080/vnc.html?host=127.0.0.1&port=50365&path=proxy/6080`
即可实时看到容器内 Chrome 的自动化执行画面。

### 共享浏览器（CDP）

该 Chrome 是**常驻的共享浏览器**：VNC 上看到的就是它。当 `TESTAGENT_ENABLE_CHROME=1` 时，`start.sh` 会在启动 Chrome 后注入两个环境变量（经 `sshd SetEnv` 传递到 SSH 会话）：

- `TESTAGENT_CDP_ENDPOINT=http://127.0.0.1:9222` —— 容器内使用，TestAgent 扩展与用户自己的自动化工具都连它。
- `TESTAGENT_CDP_EXTERNAL=http://<host>:9922` —— 容器外使用（`<host>` 为可访问的容器 IP/映射地址）。

任何 Playwright 工具都能接入同一个浏览器（画面与 VNC 同步）：

```bash
# 命令行方式
npx @playwright/mcp@latest --cdp-endpoint http://127.0.0.1:9222
```

```ts
// 代码方式
const browser = await chromium.connectOverCDP("http://127.0.0.1:9222")
```

TestAgent 插件在云端模式下会自动使用 `TESTAGENT_CDP_ENDPOINT`；也可在「设置 → 浏览器」里手动填写任意远程 CDP 地址来操作它。共享同一浏览器意味着多个工具会看到同一组标签页（单一 context），并发使用时请注意相互干扰。

注意：`dl.google.com` 需可访问（GitHub Actions 正常，国内手动构建若超时可自备 Google Chrome deb 镜像）。

## 注意事项
在docker作为容器引擎（行外全流程测试），需要在通过sandbox创建好容器后，需要在宿主机执行下 connect-fix.sh 脚本。k8s作为背后引擎（生产环境）则不需要

## 旧式 TLS 重新协商（unsafe legacy renegotiation）

部分代理或旧服务端在 TLS 握手中不发送 RFC 5746 扩展，OpenSSL 3 默认拒绝此类连接。表现为在 TSCode 里下载插件、或扩展发起 HTTPS 请求时报：

```text
write EPROTO ... SSL routines:final_renegotiate:unsafe legacy renegotiation disabled
```

镜像分两条路径启用 `UnsafeLegacyRenegotiation`（即 `SSL_OP_LEGACY_SERVER_CONNECT`）作为兜底：

- **系统 OpenSSL 工具（curl/git/openssl）**：内置 `/etc/ssl/tscode-openssl.cnf`，通过 sshd `SetEnv` 注入 `OPENSSL_CONF`。
- **Node（tscode-server、扩展宿主）**：Node 不会把 OpenSSL 的 `[system_default]` 应用到自身的 `SSL_CTX`，因此改用 `tscode-tls-legacy-renegotiation.cjs` 预加载补丁，经 `NODE_OPTIONS=--require` 注入，直接在 `tls.connect`/`tls.createSecureContext` 的 `secureOptions` 上补该 SSL_OP 位。

两条路径都由 `start.sh` 通过 sshd `SetEnv` 下发，仅影响 SSH 会话派生的进程。注意：这会略微降低 TLS 安全性（允许不安全的旧式重新协商），仅用于兼容无法升级的旧服务端/代理；若网络环境已不再需要，删除 Dockerfile 中的 `tscode-openssl.cnf` 生成与补丁 COPY，以及 `start.sh` 里的 `OPENSSL_CONF`/`NODE_OPTIONS` 注入即可。
