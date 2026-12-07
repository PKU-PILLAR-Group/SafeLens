# 将前端容器更新固化成镜像

下面从 `flagsafe-deploy` 的提交构建镜像，包含模型选择与预加载页面、已隐藏的 SAE/Explain 按钮、HTTP 调度 gateway、FRP visitor 模板及自动选队模板。构建上下文由脚本从 Git 提交生成，另加经校验的 frp 和 jrun 归档。

## 构建与发布

在可访问基础镜像仓库、APT、PyPI 和 npm 的 Linux 构建机，从这份仓库的根目录执行：

```bash
image=harbor.baai.ac.cn/llm-safety-center/safelens-explorer-frontend:flagsafe-clean-v1
bash deploy/explorer/flagsafe/build_frontend.sh "$image"
docker push "$image"
```

避免对线上容器执行 `docker commit`。它可能把容器可写层和镜像配置内的凭据带进发布物。已经写入镜像层的凭据，即使在下一层删除文件也能从旧层读取。若旧镜像存过真实凭据，更换镜像后应轮换相应凭据，并清理 registry 的旧标签、镜像缓存和含凭据的备份。FRP token 轮换涉及共享 frps 和所有用同一 token 的 frpc，应协调切换。STCP secret 要在 SafeLens 前端 visitor 和九鼎 provider 两端同步。另有九鼎 AK/SK、Harbor 凭据或 SSH 私钥时，也按各自的原发放方轮换。

## 将站点配置放在 93 宿主机

在 93 上复制 `runtime.env.example` 为 `runtime.env`，设权限 `0600`。通过受保护的部署渠道填入：

- `FRP_TOKEN` 和 `FRP_SECRET_KEY`。前者匹配现有 frps，后者两端一致。
- `SAFELENS_FRP_PROXY_NAME`。与当前九鼎镜像实际注册的 STCP 名称一致。
- `SAFELENS_BACKEND_IMAGE`。要启用试用模型预加载，使用已经验证的 `model-warmup-abc5ae9` 后端镜像或后续兼容版本。
- 九鼎 WebSocket 域名、端口、可选 Hosts IP、GPU 型号、模型及产物的共享盘路径。
- `SAFELENS_JRUN_SERVICE_URL` 和其他站点参数。8090 服务所需九鼎凭据留在提交服务的运行环境。Docker 管理权限可以读取通过 env file 注入的变量。

`FRP_TOKEN` 和 `FRP_SECRET_KEY` 在 jrun YAML 中使用 `$FRP_TOKEN` 和 `$FRP_SECRET_KEY`，在 visitor TOML 中使用模板变量。已有线上 YAML 若含写死的值，把需要保留的非敏感定制合并到仓库模板，再在宿主机挂载。使用自动选队前，先确认 8090 提交服务已经运行 jrun v0.2.1。沿用旧服务时继续使用已验证的固定队列配置。已有 `/control/jrun-http.json` 优先于环境变量，确认其中的空闲超时仍为 7200 秒。

## 从旧的两个 env 文件迁移

旧 `docker run` 通过 `--env-file safelens-runtime.env --env-file safelens-control.env` 加载运行参数。若沿用原启动方式，可以继续维护这两个文件。使用本目录的 Compose 时，按 `runtime.env.example` 创建一个 `runtime.env`，并从旧文件逐项迁移仍在使用的配置。两个文件里若有同名变量，先核对实际需要的值。可以在旧配置目录只列变量名：

```bash
awk -F= '/^[[:space:]]*[A-Za-z_][A-Za-z0-9_]*=/{print FILENAME ": " $1}' safelens-runtime.env safelens-control.env
```

| 核对项 | 新部署的值与来源 |
| --- | --- |
| 前后端镜像 | `SAFELENS_FRONTEND_IMAGE` 写新前端标签。 `SAFELENS_BACKEND_IMAGE` 用已验证的预加载镜像。若挂载的 `jrun.yaml` 写死 `job.image`，以 YAML 为准 |
| 九鼎访问 frps | `FRP_SERVER_ADDR` 写平台 WebSocket 网关域名，`FRP_SERVER_PORT=80`。DNS 需要映射时设置 `FRP_SERVER_HOSTS_IP`。FlagSafe 的 jrun 模板直接设置 `FRP_PROTOCOL: websocket` |
| 前端 visitor | Compose 使用 `host.docker.internal:3000`、`tcp`。检查旧 `/control/frp-frontend.json` 是否覆盖成了别的地址、端口或模式 |
| jrun 调度、空闲回收 | `SAFELENS_JRUN_TRANSPORT=http`，服务 URL 用前端容器能访问的真实地址。设 `SAFELENS_IDLE_TIMEOUT=7200`，同时核对保留下来的 `/control/jrun-http.json` 的 `service_url` 和 `idle_timeout` |
| 队列与 GPU | 自动选队写在 `jrun.yaml` 的 `resource_config`。确认生效模板没有引用 `$SAFELENS_QUEUE` 后，可从新 env 文件省略它。保留 GPU 型号、项目和共享路径配置 |
| 凭据 | 前端运行时仍需 `FRP_TOKEN` 和 `FRP_SECRET_KEY`。HTTP 调度用到的九鼎 AK/SK 或 token 由 8090 服务保管 |

`safelens-control.env` 是旧的启动参数文件，`/control` 是任务状态和运行配置所在的持久卷。合并 env 文件时，继续挂载现有 `/control`。修改 env 文件后，通过 `docker compose --env-file runtime.env up -d frontend` 应用更新。按现有 `docker run` 方式部署时，使用更新后的 env 文件重建容器。

## 切换容器

先识别已有状态卷和挂载位置。命令只输出挂载相关信息：

```bash
docker inspect -f '{{range .Mounts}}{{println .Type .Name .Source .Destination}}{{end}}' safelens-frontend-v8
```

在新 Compose 配置中把 `control` 绑定到现有的外部命名卷，或使用现有的宿主机目录挂载。保留原来的端口、网络和反向代理上游。如果反向代理依赖容器名或网络别名，也在新配置中沿用。用受限权限保存站点配置。确认 `runtime.env` 中 `SAFELENS_FRONTEND_IMAGE` 指向新标签，然后在 `deploy/explorer/flagsafe` 下执行：

```bash
docker compose --env-file runtime.env pull frontend
```

等用户请求结束后，停止旧前端并启动新前端。同一时间只运行一个管理该九鼎 job 的前端。

```bash
docker stop safelens-frontend-v8
docker compose --env-file runtime.env up -d frontend
docker compose --env-file runtime.env logs --tail 60 frontend
curl --noproxy '*' -fsS http://127.0.0.1:8082/api/deployment
```

验证 visitor 登录、当前九鼎 job 可见、试用可加载模型、`idleTimeoutSeconds` 为 7200 后，再按需移除停止的旧前端容器。若切换失败，可先停止新 Compose 前端，再启动旧前端。共享 frps 及 8090 服务可继续运行。
