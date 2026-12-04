# 现有镜像增量升级：常驻 GPU 模型、缓存配置和空闲回收

## 适用范围和验证

基于已有 Linux amd64 `minimal-cu126-v1/v2` 后端（Python 3.12 venv）和 v7 前端。
本包只有代码，没有 CUDA 依赖、基础镜像、模型、凭证或用户结果。
在源码环境完成 CPU API 双请求、模型复用/切换、取消恢复及空闲回收保护测试；
H100 上通过离线微型模型的 CUDA 复用/切换测试。当前构建环境无 Docker，
实际 Docker 构建和平台 jrun 停止需要在部署服务器验证。

常驻范围：共用 SafeLens wrapper 的 prompt、attribution、patching、intervention、
NLA 的基础模型及 dataset-test。任务统一串行执行；同配置复用一个基础模型，
切换模型/配置时卸载旧模型。任务结束清理 hooks 和临时数据，不卸载基础权重。
取消运行中的任务会终止并重建 worker，因此会卸载模型；后续请求可以恢复。
Jacobian Lens/SAE discovery 等特殊流程使用各自加载逻辑：先卸载共享模型避免双占，
不承诺其专用模型/SAE/lens 常驻。补丁不安装 minimal 镜像缺少的 Captum/SAELens/JLens 等 extras。
并非所有可选功能因此自动可用。

## 1. 增量构建：不下载依赖

在解压后的 SafeLens 根目录的 Bash 中执行，镜像名替换为 docker images 的真实标签：

```bash
export SAFELENS_BACKEND_BASE=safelens-explorer-backend:minimal-cu126-v1
export SAFELENS_FRONTEND_BASE=safelens-explorer-frontend:split-v7-embedded-frps
bash deploy/explorer/build_resident_images.sh
```

生成后端 `safelens-explorer-backend:resident-v1` 和前端
`safelens-explorer-frontend:split-v8-idle-control`。默认仍是官方 SSH CMD。
脚本只做本地 FROM/COPY/RUN，不执行 apt/pip/download；构建和构建后均执行离线 CPU 自检。
也可单独 docker build，参考脚本中的两条命令。后端升级常驻必须用新后端镜像。
空闲回收必须更新前端 gateway；只更新后端不会自动停止九鼎 job。

如果只想替换现有前端代码，可以把包里的 gateway.py 复制到容器对应位置并重启 gateway；
但新增环境变量仍需要重新创建容器才能传入，且 docker cp 的修改不保存在原镜像中。

## 2. 推送

以 DockerHub 为例，先登录；域名/命名空间可换为腾讯云仓库：

```bash
skopeo login --username chenjianhui97 docker.io
skopeo copy --retry-times 5 docker-daemon:safelens-explorer-backend:resident-v1 docker://docker.io/chenjianhui97/safelens-explorer-backend:resident-v1
skopeo copy --retry-times 5 docker-daemon:safelens-explorer-frontend:split-v8-idle-control docker://docker.io/chenjianhui97/safelens-explorer-frontend:split-v8-idle-control
```

如 skopeo 无法访问 Docker daemon，也可按以前方式 docker save 然后
`skopeo copy docker-archive:/path/image.tar docker://...`，但需要额外磁盘空间。

不要直接 commit 已配置凭证的运行容器。此增量 Dockerfile 不复制运行容器或 /control 内容。

## 3. 前端配置与 jrun

新前端已将 `jrun.resident.yaml` 放到 `/opt/safelens/deploy/explorer/jrun.yaml`。
保留原来的队列、GPU 型号、实验名、后端 job 名、持久输出目录、airsctl 和 jrun 登录配置。
在启动前端容器时额外传入以下环境变量（与原变量合并，不是单独运行）：

```text
SAFELENS_BACKEND_IMAGE=docker.io/chenjianhui97/safelens-explorer-backend:resident-v1
FRP_SERVER_ADDR=flagsafe-gateway.example.org
FRP_SERVER_PORT=80
FRP_PROTOCOL=websocket
HF_HOME=/你的九鼎共享存储/huggingface
HF_HUB_CACHE=/你的九鼎共享存储/huggingface/hub
SAFELENS_EXPLORER_MODEL_PATHS={}
SAFELENS_IDLE_TIMEOUT=900
```

`SAFELENS_IDLE_TIMEOUT` 是前端 gateway 参数，单位秒；默认 0 禁用。
这些示例缓存路径必须换成后端 job 确实挂载的共享目录。前端本地 Docker volume 不会自动挂到九鼎。
可以用 `SAFELENS_EXPLORER_MODEL_PATHS` JSON 指定多个非标准目录；对应模型优先从该映射读取。
新后端 FRP TOML 已支持端口/协议环境变量，jrun.commands 无需再使用 sed。
FRP 地址和端口使用你实际已经验证成功的网关入口，不能把转发目标端口当入口端口。

前端继续映射 `3000:7000` 与 `8082:8080`。启动命令仍是：

```text
/opt/venv/bin/python /opt/safelens/deploy/explorer/run_frontend.py
```

手动运行 jrun submit 时，若模板引用 SAFELENS_BACKEND_INSTANCE_ID，可以先设置随机值。
gateway 自动提交时会自动生成这个值并持久保存，不要在模板里硬编码为固定字符串。
自动回收只针对本 gateway 提交并记录的 job，且后台返回的实例 ID 必须匹配。
现有手动 job/旧版 job 没有对应所有权标记，不会被自动回收；先正常停止旧测试 job，
再由前端提交新版本进行验证。不要只因 frps 上出现一个健康后端就自动停止它。

## 4. Hugging Face 缓存

也可以直接在前端 jrun.yaml 的 job.envs 中写后端路径，不必通过变量替换：

```yaml
    HF_HOME: /你的九鼎共享存储/huggingface
    HF_HUB_CACHE: /你的九鼎共享存储/huggingface/hub
    SAFELENS_EXPLORER_MODEL_CACHE: /你的九鼎共享存储/huggingface/hub
```

HF_HOME 是 HF 根目录；HF_HUB_CACHE 是含 `models--组织--模型` 的 Hub 缓存目录。
SafeLens 优先级：SAFELENS_EXPLORER_MODEL_CACHE > HF_HUB_CACHE > HUGGINGFACE_HUB_CACHE > HF_HOME/hub > 原默认目录。
显式模型路径映射仍优先于缓存。缓存策略在启动时读取，修改后需要启动新 job。
模板默认 SAFELENS_EXPLORER_MODEL_SOURCE=local：缓存没有完整权重会报错，不联网。
需要缺失时下载，可将其改为 huggingface；仍需九鼎外网/HF 授权条件满足。

## 5. 验证

后端 GPU job 内（每条保持一行）：

```bash
/opt/venv/bin/python /opt/safelens/deploy/explorer/smoke_resident.py --cuda --hold-seconds 30
```

应显示实际设备 cuda:0、相同模型两次只加载一次、切换后加载次数为 2、
`RESIDENT_REUSE_AND_SWITCH_OK`。保留 30 秒时可观察到 GPU 显存。

前端宿主机通过完整链路查询：

```bash
curl --noproxy '*' http://127.0.0.1:8082/api/runtime
```

首次还没有模型时 model 为 null；成功提交两次相同模型的 prompt 后，workerPid 应相同，
modelLoads 应保持 1，devices 应包含 cuda:0，allocatedBytes 为实际 worker 显存。
该接口、health、job 进度轮询、runs 列表轮询都不会刷新空闲时间。
已有排队/执行/取消中尚未结束的任务会阻止回收，从任务完成后才计空闲时间。
900 秒空闲后前端发起 drain，再执行精确 job ID 的 jrun job stop，并确认终止状态。
停止中不接收新计算请求；平台状态无法确认或不支持 runtime 接口时不盲目停 job。
下一次实际请求重新申请 job，模型首次加载；结果需放持久存储，否则停止会丢容器内数据。
手动在容器里运行、绕过 API 的 GPU 任务无法纳入这个忙闲统计，不应与受管 job 混用。
