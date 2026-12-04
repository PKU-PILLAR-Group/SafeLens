# 常驻前端与按需 GPU 后端

v6 前端已内置 frps，请先阅读 [EMBEDDED_FRPS.md](EMBEDDED_FRPS.md)。
以下队列/凭证/状态恢复说明仍适用；无需再部署单独的 frps 服务。

调度单位是整个 GPU Explorer 容器，所有模型共用一个九鼎 job。没有每模型 job。

```text
浏览器 → 本地常驻容器
          Nginx → 本地网关（jrun、部署锁、状态）→ frpc visitor
                                                  ↓
                                             frps 中继
                                                  ↓
                                     九鼎 GPU Explorer job
                                     frpc → API → 模型 workers
```

打开页面、查询状态、列出模型或内置 datasets 都不会申请 GPU。第一个 POST/DELETE 后端操作
触发部署检查；已有健康隧道直接复用，已跟踪的活动 job 等待就绪，只有没有 job 或旧 job
明确终止才提交。浏览器请求会等待（默认最多 1800 秒启动等待），无需重复点击。
页面顶部每 3 秒刷新启动状态。`/api/deployment` 是本地状态接口，查询不会提交任务。

这个版本只增加后端容器生命周期管理，模型加载仍由现有 Explorer worker 实现，API 就绪
不等于模型权重已加载。后端启动后不会自动空闲关机，保持可复用；以后可另外配置回收策略。

## 1. 构建与上传

```bash
bash deploy/explorer/build_images.sh
export SAFELENS_BACKEND_IMAGE=your-registry/safelens-explorer-backend:split-v2
docker tag safelens-explorer-backend:split-v2 "$SAFELENS_BACKEND_IMAGE"
docker push "$SAFELENS_BACKEND_IMAGE"
```

如构建脚本已通过 SAFELENS_BACKEND_IMAGE 指定 registry tag，不需要再 tag。
前端镜像含 Nginx、Python 网关、固定 commit 的 jrun 和 frpc。后端含模型依赖、API 和 frpc。

**airsctl 需要由平台提供。** jrun 本身调用 `airsctl`，它不是 jrun 的 pip 依赖，也没有在此
镜像中从未知来源下载。将平台的可执行 Linux amd64 airsctl 及必要运行依赖放进一个目录，
挂载到前端 `/platform-bin`。必须是前端 Linux 镜像能执行的版本，不能用 macOS 二进制。
可在启动后验证 `docker compose ... exec frontend airsctl --help`。

## 2. 中继

在两端均可达的中继机设置 FRP_TOKEN，启动 `compose.relay.yaml`，放行 TCP 7000。
STCP 不发布后端公网端口；前端 visitor 监听容器内 127.0.0.1:7861。
网关监听 127.0.0.1:7862，只有 Nginx 8080 映射到本机 loopback。

## 3. 本地配置与启动

在运行 Compose 的终端设置：

```bash
export FRP_SERVER_ADDR=relay.example.com
export FRP_TOKEN='shared-random-token'
export FRP_SECRET_KEY='shared-random-secret'
export SAFELENS_BACKEND_IMAGE=your-registry/safelens-explorer-backend:split-v2
export SAFELENS_QUEUE=your-queue
export SAFELENS_ACCELERATOR_MODEL=your-platform-gpu-model
export SAFELENS_ARTIFACT_ROOT=/your/remote/persistent/explorer
export AIRSCTL_BIN_DIR=/your/local/linux-platform-cli-directory
docker compose -f deploy/explorer/compose.local.yaml up -d --build
```

AK/SK 可通过环境变量 AIRS_AK / AIRS_SK 传给容器；也可以交互登录，将凭证保存在命名 volume：

```bash
docker compose -f deploy/explorer/compose.local.yaml exec frontend jrun login
docker compose -f deploy/explorer/compose.local.yaml exec frontend airsctl --help
docker compose -f deploy/explorer/compose.local.yaml exec frontend jrun queues --ids
```

访问 http://127.0.0.1:8080，选择模型并提交实际操作，网关会自动调用 jrun。
无需预先手动提交 job。AK/SK 只留在容器/凭证 volume，不传给浏览器；网关不会向页面返回
jrun 原始输出，因为 jrun 可能打印含秘密的 job.envs。

平台存储挂载仍须在九鼎配置。SAFELENS_ARTIFACT_ROOT 是远程路径，本地 volumes 不会挂到九鼎。
需要 HF_HOME/HF_TOKEN 等时，修改 jrun.yaml 的 job.envs；这个 YAML 会随前端镜像打包，修改后重建，
或用只读 volume 覆盖 `/opt/safelens/deploy/explorer/jrun.yaml`。
镜像认证同样由九鼎平台配置。默认申请 1 GPU，改变资源数量请修改 YAML。

## 4. 复用与恢复

- `/control` volume 保存 `.jrun/jobs.json`、deployment.json 和进程锁。
- `/root/.jrun` volume 保存用户级 jrun 登录信息。
- 重启前端保留这两个 volume，会复用原后端 job，不重新申请 GPU。
- 手动创建的已有后端：隧道健康时直接复用；若尚未就绪，可指定 SAFELENS_EXISTING_JOB_ID。
- 活动 job 状态不明或查询失败时不会重复提交，以免多占 GPU。
- 提交中断且没有 job ID 时保持 `submission_uncertain`；先人工核查专用 experiment，确认没有
  活动 job 后再清理 `/control/deployment.json`，不要盲目删除控制 volume。
- 启动超时保留 job ID，下一次操作继续检查同一个 job。
- 后端接收 POST 后网络断开，网关不会自动重放请求，避免重复执行分析。

默认专用 experiment 为 safelens-explorer、job 名 flagsafe-interpeterbility-backend。
空闲保留时间默认 43200 秒（12 小时），不是 SSE 心跳间隔；SSE 仍每 10 秒保活。
HTTP 模式的 /control/jrun-http.json 可设置 job_name 与 idle_timeout，优先于容器环境变量。
从旧名称迁移时先等待任务完成并停止旧 job，再执行 configure_light_launch.py，检查通过才切换。
可以通过 SAFELENS_EXPERIMENT_NAME / SAFELENS_BACKEND_JOB_NAME 改名；多个独立部署还需要
不同 frp proxy 名和 secret，避免固定 safelens-api 的冲突。
提交使用固定版本 jrun 的 CLI 与 tracker，支持明确终止状态才替换已有同名 job。

## 5. 运维

```bash
curl http://127.0.0.1:8080/api/deployment
docker compose -f deploy/explorer/compose.local.yaml logs -f frontend
docker compose -f deploy/explorer/compose.local.yaml exec -w /control frontend \
  jrun job status safelens-explorer-api
```

需要主动释放 GPU 时：

```bash
docker compose -f deploy/explorer/compose.local.yaml exec -w /control frontend \
  jrun job stop safelens-explorer-api
```

停止后，下一次实际操作会按需启动新的后端 job。
网关只面向本机，通过 loopback 8080 使用；若改成公网或多人访问，先增加认证与 HTTPS。
