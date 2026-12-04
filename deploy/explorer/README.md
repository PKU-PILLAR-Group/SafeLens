# Explorer 分离部署（九鼎 + jrun + frp）

FlagSafe 的九鼎 job、共享 frps、前后端镜像和启动说明请见 [FlagSafe 部署手册](flagsafe/README.md)。

**当前默认部署已升级为按需启动 GPU 后端。请使用 [ON_DEMAND.md](ON_DEMAND.md) 的配置与命令。**
前端已迁移到 Ubuntu 24.04 并包含 sshd；新离线包与标签说明见 [UBUNTU_SSHD.md](UBUNTU_SSHD.md)。
前端容器增加了本地部署网关和 jrun；下面的步骤保留为隧道与手动部署背景说明，
其中只传 FRP 环境变量的旧 frontend `docker run` 示例不包含自动提交所需配置。

架构：浏览器 → 本地前端容器（Nginx `/api` + frpc visitor）→ frps 中继 → 九鼎后端容器（frpc provider + FastAPI）。

前端只有静态资源和反向代理；模型、任务队列、SSE、artifact 文件均在九鼎后端。
前端保持相对路径 `./api`，不用重新编译 API 地址，也不需要跨域设置。
Nginx 禁用代理缓冲并设置长超时，保证 SSE 实时转发。
后端使用 `create_app(serve_web=False)`，不依赖前端构建产物；沿用单 worker，避免内存任务队列被多个 worker 分割。

## 1. 网络前提与密钥

两端都必须能主动连接一个 frps 地址的 TCP 7000 端口。如果本地机器能被九鼎访问，frps 可运行在本地；
如果两端都在 NAT 后面，使用一台两端可达的中继服务器。frp 不会凭空提供可达地址。
使用 STCP，后端 API 不在中继上发布任何公网端口；visitor 7861 仅供 Docker 内部 Nginx 使用。
visitor 只监听前端容器的 loopback；仅前端 8080 映射到主机 loopback。

在本地、提交 jrun 的终端与中继环境分别配置（不要提交实际密钥）：

```bash
export FRP_SERVER_ADDR=relay.example.com
export FRP_TOKEN='replace-with-random-token'
export FRP_SECRET_KEY='replace-with-another-random-secret'
```

frps、两端 frpc 使用相同 FRP_TOKEN；两端 frpc 使用相同 FRP_SECRET_KEY。
TOML 中 `.Envs` 模板由 frp 启动时展开。TLS 传输已启用；若需要服务端身份验证，
配置自有证书以及 frpc 的 `transport.tls.trustedCaFile` / `serverName`，挂载相应 CA 文件。
本地前端默认只供本机浏览器访问；要多人访问，额外配置 HTTPS 与访问认证。

## 2. 中继

在中继服务器的仓库目录：

```bash
docker compose -f deploy/explorer/compose.relay.yaml up -d --build
docker compose -f deploy/explorer/compose.relay.yaml logs -f
```

放行 TCP 7000，尽可能限制为本地与九鼎出口 IP。不要将后端 7861 暴露公网。

## 3. 九鼎后端镜像与持久化

```bash
export SAFELENS_BACKEND_IMAGE=your-registry/safelens-explorer-api:split-v1
docker build -f deploy/explorer/Dockerfile.backend -t "$SAFELENS_BACKEND_IMAGE" .
docker push "$SAFELENS_BACKEND_IMAGE"
```

默认镜像使用 PyTorch 2.7.1 / CUDA 12.6。可通过 `--build-arg BACKEND_BASE_IMAGE=...`
指定九鼎驱动兼容的运行环境。镜像内已安装 frpc 与 Explorer 模型依赖，构建后仍需在目标 GPU 做兼容性检查。
J-Lens 不在默认 extras 中，若使用它，在后端镜像安装 `.[jlens]`。

九鼎的 artifact/model cache 持久化需要平台侧挂载共享存储；jrun YAML 不会自动上传本地目录。
`SAFELENS_ARTIFACT_ROOT` 必须是任务容器内可写的持久化路径。
如需 HF_HOME、HF_TOKEN、模型路径映射等，将它们添加到 jrun `job.envs`，使用提交端环境变量。
不要把本地机器的路径当成九鼎挂载路径。

## 4. jrun 提交

```bash
uv tool install git+https://github.com/AISafetyHub/jrun.git
jrun init
jrun login
jrun queues
export SAFELENS_QUEUE=your-queue
export SAFELENS_ACCELERATOR_MODEL=your-gpu-model
export SAFELENS_ARTIFACT_ROOT=/your/mounted/storage/explorer
env -u http_proxy -u https_proxy jrun submit deploy/explorer/jrun.yaml --dry-run
env -u http_proxy -u https_proxy jrun submit deploy/explorer/jrun.yaml
jrun job status safelens-explorer-api
```

使用专用 `safelens-explorer` experiment。新版 jrun 每次提交会替换 experiment 的任务配置列表，
不要复用包含其他业务任务的 experiment。命令来自当前 jrun 文档；老版本的 init/status 参数不同。
backend supervisor 同时启动 uvicorn 与 frpc；任一进程退出会停止另一进程，并让任务失败。
默认后端端口为 7861，修改端口时也要同步修改 provider TOML 的 localPort。

## 5. 本地前端

```bash
docker compose -f deploy/explorer/compose.local.yaml up -d --build
docker compose -f deploy/explorer/compose.local.yaml logs -f
curl --fail http://127.0.0.1:8080/api/health
```

浏览器打开 `http://127.0.0.1:8080`。通过 EXPLORER_WEB_PORT 修改主机端口。
页面可以在隧道未就绪时加载，但 API 请求会返回 502；以 `/api/health` 为端到端连通标准。
frpc 使用 `loginFailExit=false`，中继重启后自动重新连接。

## 两个镜像的构建、导出与独立运行

在仓库根目录（需要可运行的 Docker daemon；九鼎普通 pod 通常不能嵌套 Docker）：

```bash
bash deploy/explorer/build_images.sh
```

产物为 `dist/explorer-images/safelens-explorer-{frontend,backend}.tar` 与 SHA256SUMS。
设置 SAFELENS_BACKEND_IMAGE / SAFELENS_FRONTEND_IMAGE 可以改变镜像 tag。
当前研发 pod 已安装 Docker，但构建遇到 `unshare: operation not permitted`：缺少
namespace 权限，因此上述产物需要在宿主机、Docker Desktop 或允许构建的 CI 上生成。
无法仅靠安装 Docker 解决这一平台权限限制。

逐步执行等价命令：

```bash
docker build -f deploy/explorer/Dockerfile.backend -t safelens-explorer-backend:split-v1 .
docker build -f deploy/explorer/Dockerfile.frontend -t safelens-explorer-frontend:split-v1 .
docker save -o safelens-explorer-backend.tar safelens-explorer-backend:split-v1
docker save -o safelens-explorer-frontend.tar safelens-explorer-frontend:split-v1
```

模型权重不打包进镜像：通过九鼎模型 cache / HF_HOME 下载或挂载。frpc 与运行环境已经包含在两个镜像中。
本地接收镜像后：

```bash
docker load -i safelens-explorer-frontend.tar
docker run -d --name safelens-explorer-web --restart unless-stopped \
  -p 127.0.0.1:8080:8080 \
  -e FRP_SERVER_ADDR -e FRP_TOKEN -e FRP_SECRET_KEY \
  safelens-explorer-frontend:split-v1
```

后端导入后，可在带 NVIDIA Container Toolkit 的主机验证（九鼎由 jrun 启动，不需要在 pod 内 docker run）：

```bash
docker load -i safelens-explorer-backend.tar
docker run -d --name safelens-explorer-api --gpus all --shm-size 16g \
  -v /your/artifact/storage:/data \
  -e FRP_SERVER_ADDR -e FRP_TOKEN -e FRP_SECRET_KEY \
  -e FRPC_CONFIG=/opt/safelens/deploy/explorer/frpc-provider.toml \
  safelens-explorer-backend:split-v1
```

后端不发布主机端口。通过前端 `curl --fail http://127.0.0.1:8080/api/health` 验证整个隧道。
后端镜像需上传到九鼎可访问的 registry，再把完整 registry tag 配置为 SAFELENS_BACKEND_IMAGE。

## 排查

- 页面 200、API 502：查看 visitor/provider 日志，确认双方 token、secret、proxy name 与 frps 地址一致。
- 无法连接中继：检查 DNS、九鼎出口策略及 TCP 7000 防火墙。
- SSE 等到任务结束才出现：确保所有额外代理都关闭 buffering；本配置已经关闭。
- API 通、模型任务失败：检查 GPU/PyTorch、可选依赖、模型权限和后端持久化目录，和隧道连接分开排查。
- 旧的一体化 Dockerfile 和 `safelens explorer` 仍然可用。

参考：[jrun 中文文档](https://github.com/AISafetyHub/jrun/blob/main/README_zh.md)、
[frp](https://github.com/fatedier/frp)、[STCP 配置](https://github.com/fatedier/frp/blob/v0.65.0/conf/frpc_full_example.toml)。
