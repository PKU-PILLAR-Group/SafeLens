# 修复首次启动长请求、进度断流与 Captum 缺失

包含前端编译资源、保留现有 gateway 修改的异步启动安装器、后端 API/worker 补丁、
以及 Linux amd64 / Python 3.12 离线 Captum/Matplotlib wheels。不含模型、CUDA 大依赖或凭证。

## 改动

1. 网页在推理/分析/preflight/tokenize 等 POST 前，调用短请求 POST /api/deployment/start。
   网关立即返回 200/202，并后台提交 jrun；网页每两秒 GET deployment 等待就绪，
   就绪后才提交一次真正的模型任务，避免首次请求跨越数分钟排队/启动而被外层代理 504。
   网页多处请求合并同一次启动等待；取消/卸载时不再发出尚未提交的模型请求。
2. 进度原生 SSE 断开后，查询同一个 /api/jobs/{id}，不 POST 新任务，不叠加 GPU 队列。
   临时网络故障退避查询；真正任务 error 会显示其诊断，任务 404/410 才提示不可用。
3. 后端 SSE 每十秒发一次注释心跳（不改变进度、不带大结果），防止模型加载/归因期间
   没有状态变化导致代理空闲超时。归因缺依赖时在加载大模型前快速失败。
4. 后端增量镜像离线补齐 captum==0.9.0 及 Matplotlib 依赖，约 25MB wheels，
   用已安装包的版本约束保护现有 Torch/CUDA/NumPy，不执行 --upgrade。

这是等待和进度恢复机制修复，不是让九鼎调度或模型加载本身更快。
经典 API 没有 deployment/start 时兼容 404/405；真正冷启动分离架构需要同时更新网关和网页。
已有 HTTP lifecycle/kill/提交失败重试补丁不被覆盖，jrun.yaml、模型缓存路径、FRP、凭证不变。
此更新不替代 jrun-server 的 --overwrite/终止状态过滤修复；服务端仍交互询问时，网页会显示实际提交失败。

## 一、更新现有前端（先等当前计算任务完成）

在前端宿主机执行，不需进入容器或重建前端镜像。先装网关路由，再更新网页：

```bash
tar -xzf safelens-startup-stream-update-20261112.tar.gz
docker exec safelens-frontend-v8 mkdir -p /tmp/safelens-startup-gateway
docker cp safelens-startup-stream-update/frontend/gateway/. safelens-frontend-v8:/tmp/safelens-startup-gateway/
docker exec safelens-frontend-v8 /opt/venv/bin/python /tmp/safelens-startup-gateway/install_startup_gateway.py
docker restart safelens-frontend-v8
docker cp safelens-frontend-v8:/usr/share/nginx/html ./safelens-web-before-stream-update
docker cp safelens-startup-stream-update/web/assets/. safelens-frontend-v8:/usr/share/nginx/html/assets/
docker cp safelens-startup-stream-update/web/index.html safelens-frontend-v8:/usr/share/nginx/html/index.html
docker cp safelens-startup-stream-update/web/build-info.json safelens-frontend-v8:/usr/share/nginx/html/build-info.json
```

浏览器强制刷新，普通首页历史仍为空。确认部署版本：

```bash
curl --noproxy '*' http://127.0.0.1:8082/build-info.json
```

应包含 `startup-stream-20261112`。浏览器 Network 中先看到短的 deployment/start 与
持续 deployment 查询，backendHealthy=true 后才出现 jobs/prompt。SSE 出错时只 GET 原任务 ID，
不会再次 POST。不要再用反复点击 Retry 的方式恢复一个尚在运行的任务。
网关安装器保留 HTTP 生命周期、CLI bypass 等本地修改，备份 gateway.py.before-async-startup。
此处默认容器原本用 run_frontend.py 作为主命令；若主命令仅是 sshd，需另恢复服务启动。
docker cp 修改只在当前容器中保留；删除重建后需要重新应用或烘焙到派生镜像。

## 二、离线增量构建后端

在有 Docker 和旧后端镜像的构建服务器，解压同一包并执行：

```bash
cd safelens-startup-stream-update
docker build --pull=false --network=none --build-arg BASE_IMAGE=harbor.baai.ac.cn/llm-safety-center/safelens-explorer-backend:minimal-cu126-v2 -f Dockerfile.backend -t harbor.baai.ac.cn/llm-safety-center/safelens-explorer-backend:startup-stream-v1 .
docker push harbor.baai.ac.cn/llm-safety-center/safelens-explorer-backend:startup-stream-v1
```

BASE_IMAGE 必须是服务器实际已有、此前 Python 3.12 /opt/venv 的 minimal/resident 后端。
不修改该基镜像的 worker 模式、sshd、FRP；原来常驻的保持常驻，原来逐任务加载的保持原模式。
构建阶段执行真实微型模型四步归因自检，成功显示 CAPTUM_ATTRIBUTION_OK，失败则停止构建。
本次编码环境没有 Docker，镜像构建须在你的服务器完成；本地已完成离线依赖解析和 CPU 归因验证。

将前端 jrun.yaml 的 job.image 或其引用的 SAFELENS_BACKEND_IMAGE 改为新镜像地址。
若通过容器环境变量配置，修改 env 文件后需重新创建前端容器；仅 docker restart 不更新环境。
确认当前任务完成，再通过 jrun 服务停止旧后端并触发新 job。当前运行的旧 job 不会随镜像推送自动升级。
不要 commit 带密钥的运行容器；结果/权重仍需九鼎持久存储挂载。

只更新前端即可避免断流后重复创建任务；解决 Captum 缺失和 SSE 心跳需要新后端镜像。
归因默认 32 步不变，首次验证可在 UI 先用较少步数；并不承诺 7B 模型必然快速完成。

## 三、外层代理

保持 /interpretability/ 对应 location 的 SSE 配置；不要替换原 proxy_pass 等内容：

```nginx
proxy_buffering off;
proxy_read_timeout 3600s;
proxy_send_timeout 3600s;
```

新异步启动减少长 POST 504；心跳和轮询恢复减少进度通道的空闲断开，但不能保证所有外部网关永不断连。
需要修改时先 nginx -t 再 reload，无需随意重启 Docker。原来的 client_max_body_size 配置仍应保留。

## 验证边界

测试覆盖异步启动快速返回及合并、未就绪不发模型请求、SSE 断开后恢复原任务、心跳、
取消等待不提交、以及原有聊天/归因/steering 流程。依赖包来自 PyPI，离线解析针对原始 base wheelhouse。
没有实际调用你的 jrun 服务、没有停止真实 GPU job，也未对你已部署的 7B 模型做耗时承诺。
