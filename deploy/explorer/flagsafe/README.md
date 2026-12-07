# FlagSafe 部署 SafeLens Explorer

这个部署使用 Linux amd64 前端容器、宿主机共享 frps 和九鼎 GPU job。前端包含 Nginx、静态网页、API 网关和 STCP visitor。GPU job 按需启动，运行 Explorer API、常驻 GPU worker 和 STCP provider。

```text
浏览器 → 93 宿主机 :8082 → Nginx :8080 → API 网关 :7862
                                             ↓
                                  visitor 127.0.0.1:7861
                                             ↓ TCP :3000
                                       宿主机共享 frps
                                             ↑
九鼎 frpc provider → OpenResty 网关 :80 /~!frp → 宿主机 :3000
        ↓
九鼎 Explorer API 127.0.0.1:7861
```

九鼎使用 `websocket` 传输。OpenResty 依据 HTTP `Host` 和路径 `/~!frp` 把请求转给 frps，并保留 WebSocket Upgrade。frpc 在升级后的连接内完成 FRP TLS 握手。前端 visitor 直接连 Docker 宿主机的 3000 端口。浏览器入口可以由站点网关单独终止 HTTPS。

已有前端容器积累了更新时，可按 [前端镜像重建与凭据迁移](FRONTEND_IMAGE.md) 固化到新镜像。

## 1. 复用已构建的镜像

部署使用此前发布到 Harbor 的两个 Linux amd64 镜像：

| 角色 | 镜像 |
| --- | --- |
| 前端 | `harbor.baai.ac.cn/llm-safety-center/safelens-explorer-frontend:host-frps-20261119-r5` |
| 九鼎 GPU 后端 | `harbor.baai.ac.cn/llm-safety-center/safelens-explorer-backend:full-update-20261128-proxy-v1` |

已有前端容器可以继续使用它当前的镜像。在 93 上用 `docker inspect -f '{{.Config.Image}}' safelens-frontend-v8` 查询引用。新部署从 Harbor 拉取前端镜像，由九鼎按 `job.image` 拉取后端镜像。前端运行机和九鼎分别需要镜像拉取权限。若前端运行机通过离线文件交付镜像，可从已有镜像的机器执行 `docker save`，在目标机执行 `docker load`。

从分支目录复制运行配置并填写站点值：

```bash
cd deploy/explorer/flagsafe
cp runtime.env.example runtime.env
chmod 600 runtime.env
```

历史镜像的增量构建来源见 [前端 v7](../FRONTEND_V7.md)、[共享 frps 配置](../EMBEDDED_FRPS.md)、[后端离线基础镜像](../OFFLINE_BACKEND.md) 和 [后端代理名补丁](../proxy-name-update/README.txt)。

## 2. 配置九鼎及镜像运行参数

自动选队要求提交服务实际运行 jrun v0.2.1。现有部署先按 [jrun 自动选队升级](JRUN_AUTO_QUEUE.md) 更新服务和 YAML。

前端启动时读取 [runtime.env.example](runtime.env.example) 的同结构 `runtime.env`，并把 [jrun.yaml](jrun.yaml) 提交给 jrun。配置部署端运行变量：

| 变量 | 值 |
| --- | --- |
| `FRP_SERVER_ADDR` | 平台分配的 WebSocket 网关域名，填写纯域名 |
| `FRP_SERVER_PORT` | 网关 HTTP 端口，已验证的部署使用 `80` |
| `FRP_SERVER_HOSTS_IP` | 域名在九鼎解析失败时，填写平台确认的网关 IP。DNS 正常时留空 |
| `SAFELENS_FRP_PROXY_NAME` | 已有后端镜像注册的 STCP 名称。改名包默认是 `safelens-explorer-api`，构建时也可指定其他值。以新 job 日志中的实际名称为准 |
| `FRP_TOKEN`、`FRP_SECRET_KEY` | 前者匹配共享 frps token，后者是 visitor 和 provider 共同持有的 STCP secret |
| `SAFELENS_JRUN_SERVICE_URL` | 前端容器内可达的 jrun HTTP 服务地址。默认示例使用 Docker 宿主机的 8090 |
| `SAFELENS_EXPERIMENT_NAME`、`SAFELENS_BACKEND_JOB_NAME` | 九鼎实验和独立 job 名称。替换旧前端时应核对实际正在管理的 job 名称 |
| `SAFELENS_ACCELERATOR_MODEL` | jrun 自动选队时匹配的 GPU 型号，使用 `jrun queues` 显示的完整名称 |
| `SAFELENS_ARTIFACT_ROOT`、`HF_HOME`、`HF_HUB_CACHE` | 从九鼎 job 内能访问并持久化的工作区与模型缓存。资源、GPU 和共享内存可在 YAML 中调整 |
| `SAFELENS_EXPLORER_MODEL_PATHS` | 可选的 JSON 对象，将模型名映射到九鼎内的本地模型目录。例如 `{"google/gemma-3-4b-it":"/share/models/gemma-3-4b-it"}` |
| `SAFELENS_IDLE_TIMEOUT` | 空闲回收秒数，示例为两小时（7200 秒）。设为 0 可关闭回收 |

九鼎已有合适的 DNS 时让平台维护解析。填写 `FRP_SERVER_HOSTS_IP` 后，jrun 会在启动后端之前为每个 job 补上指定的 Hosts 映射。该模式需要 job 用户能写 `/etc/hosts`。平台也可在 Pod 创建时注入 Hosts 映射。映射的域名保留在 frpc 配置中，OpenResty 用域名来匹配路由。

把实际凭据留在部署主机。jrun HTTP 服务需要预先配置对目标队列有效的服务端登录，并提供 `/status`、`/submit` 和 `/kill`。从 93 本机确认服务运行：

```bash
curl --noproxy '*' -fsS --max-time 10 'http://127.0.0.1:8090/status?limit=20'
```

使用 `host.docker.internal:8090` 时，服务也要能从 Docker 网桥访问。仅监听宿主机回环的服务应通过管理员已有的内网地址或转发提供给前端。根据部署端的网络把 jrun 控制接口限制在可信网络内。需要 CLI 模式时，参考 [jrun 登录及配置](../README.md) 和 [按需提交](../ON_DEMAND.md)。

## 3. 确认共享 frps，启动前端

先在前端宿主机确认 frps 正监听 3000：

```bash
sudo ss -ltnp 'sport = :3000'
docker logs --tail 30 safelens-frps
```

已有共享 frps 时复用它。需要新建中继时，可用已拉取的前端镜像中的 frps 二进制和 [frps.toml](frps.toml) 启动。将同一份 `FRP_TOKEN` 写入权限为 0600 的 `frps.env`：

```bash
frontend_image=$(sed -n 's/^SAFELENS_FRONTEND_IMAGE=//p' runtime.env)
docker run -d --name safelens-frps --restart unless-stopped --network host \
  --env-file ./frps.env \
  -v "$PWD/frps.toml:/etc/frp/frps.toml:ro" \
  "$frontend_image" /usr/local/bin/frps -c /etc/frp/frps.toml
```

在 93 上从分支的 `deploy/explorer/flagsafe` 目录运行。Compose 读取上一级目录里的 visitor TOML，并挂载到旧镜像需要的位置：

```bash
docker compose --env-file runtime.env pull
docker compose --env-file runtime.env up -d
docker compose --env-file runtime.env logs --tail 80 frontend
```

容器直接复用 Harbor 预构建镜像。Compose 挂载 visitor 配置，以环境变量指定 `serverName`，并显式执行 `/opt/venv/bin/python /opt/safelens/deploy/explorer/run_frontend.py` 来启动 Nginx、网关和 visitor。默认发布宿主机 `127.0.0.1:8082` 到容器 8080。站点网关在别处访问 93 时，把 `SAFELENS_FRONTEND_BIND` 设为可供该网关访问的宿主机地址。visitor 的 7861 仅供容器内网关使用。共享 frps 的 3000 由宿主机处理。

迁移已有前端时，先核对实际 `/control` 卷、`SAFELENS_JRUN_CONFIG`、`frp-frontend.json` 和 `jrun-http.json`。这两个 JSON 的值可以覆盖环境变量，迁移时应确认其中的地址、端口和 job 名称。保留原有卷和凭据，确认旧前端交出同一 job 的管理权后，再启动新前端。需复用现有卷时，可把 Compose 的 `control` 声明改为已有的外部卷名称。修改 env 后执行 `docker compose --env-file runtime.env up -d` 让容器读取新值。

已有 HTTP 调度的容器可以在 `/control/jrun-http.json` 中把 `idle_timeout` 改为 `7200`，保留其余键。先备份配置，等正在使用页面的任务完成，再重启同一个前端容器。重启会暂时中断页面请求和日志流，容器内的配置及挂载卷会保留。通过 `/api/deployment` 确认 `idleTimeoutSeconds` 为 `7200`。网关会等待活跃任务结束再回收它管理的九鼎 job。

## 4. 验证部署

访问根路径查看介绍页，走 `/try` 打开 Explorer。提交模型任务会触发 `POST /api/deployment/start` 并等待后端就绪。可在宿主机手动验证：

```bash
curl --noproxy '*' -fsS -X POST http://127.0.0.1:8082/api/deployment/start
curl --noproxy '*' -fsS http://127.0.0.1:8082/api/deployment
curl --noproxy '*' -fsS http://127.0.0.1:8082/api/runtime
```

启动请求的 HTTP 202 表示异步等待。九鼎 job 日志应出现 `login to server success` 和 `[safelens-explorer-api] start proxy success`，实际名字以配置为准。状态接口的 `backendHealthy: true` 表示网关的健康检查通过。再看 `/api/runtime` 是否返回 Explorer 的运行信息，并提交一次小任务确认日志和任务事件能够返回。

在九鼎 job 内检查本地 API：

```bash
/opt/venv/bin/python -c 'import urllib.request; print(urllib.request.urlopen("http://127.0.0.1:7861/api/health",timeout=5).read().decode())'
```

## 5. 常见故障

| 现象 | 排查 |
| --- | --- |
| 域名解析失败 | 在九鼎 job 检查 `getent hosts 网关域名`。通过平台 DNS 或 `FRP_SERVER_HOSTS_IP` 让域名指向网关 IP |
| IP 访问返回 OpenResty 404，域名返回 101 | 网关使用 Host 路由。用域名作为 `FRP_SERVER_ADDR`，端口使用平台入口端口 |
| `bad status` 或 OpenResty 404 | 检查 `/~!frp` 路由和 HTTP Upgrade 头是否被转给共享 frps |
| TLS `WRONG_VERSION_NUMBER` | 检查实际入口协议。HTTP 80 使用 `websocket`，外层 TLS 的入口使用平台确认的地址和 `wss` |
| `token in login doesn't match` | 对照九鼎 job 和 frps 的 token |
| `proxy … already exists` 每约 30 秒重试 | 在共享 frps 的日志查同名代理注册成功的一行，记录 run ID。在对应九鼎 job 日志用 run ID 确认是谁占用。并存时使用独立的 STCP 名称 |
| `custom listener … doesn't exist` | 核对 provider 是否注册成功、visitor 的 `serverName` 是否同名，再确认两端连接同一个 frps |
| `/api/deployment` 200，`/api/runtime` 503 | 看 `backendHealthy`、`phase` 和 `message`，对照九鼎 job 日志。先确认 provider 注册，再确认 7861 上的 API |
| 健康检查通过，`/api/runtime` 404 | 用运行接口和模型状态确认连到的是 Explorer。检查是否误连了同名 STCP provider |

用 `curl --resolve` 在九鼎验证指定网关 IP 和域名 Host 组合。将下面的示例值替换为该部署实际配置：

```bash
curl --noproxy '*' --http1.1 -sS -D - -o /dev/null --max-time 5 \
  --resolve 'flagsafe-gateway.example.org:80:192.0.2.10' \
  -H 'Origin: http://flagsafe-gateway.example.org' -H 'Connection: Upgrade' \
  -H 'Upgrade: websocket' -H 'Sec-WebSocket-Version: 13' \
  -H 'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==' \
  'http://flagsafe-gateway.example.org/~!frp'
```

响应为 `101 Switching Protocols` 时升级已完成，随后 curl 等待 FRP 数据而超时属于预期情况。用一次实际的 frpc 登录确认 token。只测试登录时可用临时 TOML，写入 `serverAddr`、`serverPort`、`transport.protocol = "websocket"`、`transport.tls.enable = true`、`auth.method = "token"` 和 `auth.token = "{{ .Envs.FRP_TOKEN }}"`，用 `timeout 20s env -u http_proxy -u HTTP_PROXY frpc -c 临时文件.toml` 在九鼎运行。

在 frps 宿主机查看当前连接及 STCP 注册：

```bash
sudo ss -tnp state established '( sport = :3000 )'
docker logs safelens-frps 2>&1 | grep -F 'new proxy [safelens-explorer-api]' | tail -30
```

若启用了 frps Dashboard，可从当地主机查看 `/api/proxy/stcp` 的在线状态。[frp 0.65.0 Dashboard 接口](https://github.com/fatedier/frp/blob/v0.65.0/server/dashboard_api.go)

### 旧部署更新与回滚

旧镜像如需单独修复代理名，见 [后端镜像增量构建](../proxy-name-update/README.txt)。旧版前端 visitor 还可能把 `serverName` 写死在 `/etc/frp/frpc-frontend.toml`。更新该文件后需重启 visitor。当前 Compose 会挂载 visitor TOML。把 `SAFELENS_FRP_PROXY_NAME` 设成预构建后端实际注册的名称，重新创建前端容器应用环境变量。

回滚时恢复上一个镜像标签、相配的 jrun 配置及 STCP 名称，并先确认现有九鼎任务的状态。已有 job 仍使用提交时的镜像参数，更新 YAML 会在下一次提交时生效。

### 更新试用入口的模型预加载

线上 GPU job 需先支持 `/api/model-warmup`，再更新前端静态资源。后端增量镜像复用现有后端镜像的 CUDA、Python 和 FRP 配置。用实际正在运行的 GPU 镜像作为 `BASE_IMAGE`，确保继续使用同一个 STCP 代理名。

从仓库根目录运行，先设置可推送的 `backend_image` 新标签：

```bash
docker build --pull=false --network=none \
  -f deploy/explorer/flagsafe/Dockerfile.model-warmup -t "$backend_image" .
docker push "$backend_image"
```

更新前端实际提交的 jrun 配置中的 `job.image`（或其变量 `SAFELENS_BACKEND_IMAGE`）。下一次九鼎 job 启动后，确认后端使用新镜像。前端可继续用现有容器，保留原 API 网关和 FRP 配置。

在有 Node 22 的机器执行 `npm ci --prefix apps/local_explorer` 和 `npm run build --prefix apps/local_explorer`。把 `apps/local_explorer/dist` 传到前端宿主机并备份容器原来的静态文件，再把新文件复制进去：

```bash
docker cp safelens-frontend-v8:/usr/share/nginx/html ./safelens-web-before-warmup
docker cp apps/local_explorer/dist/. safelens-frontend-v8:/usr/share/nginx/html/
```

点击“立即试用”后选择模型并确认，页面会依次等待 GPU job 就绪和模型载入，最后进入已选好模型的对话。试用对话的分析操作隐藏 SAE 和 Explain，模型下拉菜单可继续切换模型。
