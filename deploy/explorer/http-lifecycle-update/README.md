# 本地 jrun HTTP 服务：正式提交与空闲 /kill 回收

兼容已部署的 v8 前端（包括之前的 HTTP submit 测试/性能补丁），仅更新 Python 网关，
不更新网页、不改 nginx/FRP/jrun.yaml、不要求重建后端或安装 airsctl。

调用现有服务约定：

- POST /submit：multipart `file=Single.yaml`，前端先展开现有 YAML 的环境变量。
- GET /status：`{"exit_code":0,"stdout":"NAME STATUS ... table","stderr":""}`，支持 ANSI 超链接里的 job ID。
- POST /kill：`{"name_or_id":"SAFELENS_BACKEND_JOB_NAME 的实际值"}`，检查 HTTP 状态和整数 exit_code=0，
  再通过 /status 确认已终止。不会把平台 ID 当作 /kill 的 name_or_id 参数。

启动、查询、停止均使用 HTTP，不再依赖前端容器的 jrun/airsctl。
原 CLI 模式默认保留；只有显式设置 transport=http 或 SAFELENS_JRUN_TRANSPORT=http 才启用。

## 宿主机安装（无需进入容器）

先确认当前正在执行的推理/分析任务已经结束，再安装并重启前端：

```bash
tar -xzf safelens-http-idle-release-20261111.tar.gz
docker exec safelens-frontend-v8 mkdir -p /tmp/safelens-http-lifecycle
docker cp safelens-http-idle-release/runtime/. safelens-frontend-v8:/tmp/safelens-http-lifecycle/
docker exec safelens-frontend-v8 /opt/venv/bin/python /tmp/safelens-http-lifecycle/install_http_lifecycle.py
docker cp safelens-http-idle-release/jrun-http.example.json safelens-frontend-v8:/control/jrun-http.json
docker restart safelens-frontend-v8
```

安装器备份 gateway.py.before-http-lifecycle，只插入相关调用，不整体替换用户的 start/submit 逻辑。
识别不到代码结构则不写入；支持重复执行。旧的临时 submit_only=1 路径仍保留，但正式使用不要加该参数。
当前容器须原本通过 run_frontend.py 主命令运行；若仅启动 sshd，需要另行启动前端服务。
不要在已有服务运行时再 nohup 启动第二份。
若自定义了 SAFELENS_CONTROL_ROOT，配置应复制到该目录的 jrun-http.json，而不是默认 /control。
若已有同名配置，先备份并合并，保留你自定义的 service_url。

## 配置

`/control/jrun-http.json` 启动时读取，示例内容：

```json
{"transport":"http","idle_timeout":900,"adopt_existing":true}
```

- idle_timeout：秒，900=15 分钟；0 禁用回收（HTTP 调度仍可用）。测试可先设 60 或 120。
- adopt_existing=true：明确允许接管 /status 中与 SAFELENS_BACKEND_JOB_NAME 完全同名的现有后端。
  安装前务必等待原有任务结束，尤其旧后端没有全局忙闲接口时。设为 false 则只回收本控制器提交的 job。
- job 名只读取前端已有环境变量 SAFELENS_BACKEND_JOB_NAME（默认 safelens-explorer-api）。
  YAML 展开后的 job.name 必须一致，否则拒绝提交，避免启动一个名字、停止另一个。
- service_url 可显式指定，例如 http://172.17.0.1:8090。不要把这个示例 IP 当固定地址。
  未指定时沿用 /control/jrun-submit-url.txt、SAFELENS_JRUN_SUBMIT_URL，或识别 Docker 默认网关:8090。
  前端容器内的 127.0.0.1 并不是宿主机。与 jrun-server 不同宿主机时必须指定可达 URL。
- 配置文件优先于环境变量 SAFELENS_JRUN_TRANSPORT / SAFELENS_JRUN_SERVICE_URL / SAFELENS_IDLE_TIMEOUT。
  修改配置需要重启前端，不需要重建镜像；重启不应删除 /control 数据卷。

## 回收规则和安全边界

- health、deployment、job 进度/SSE 查询、runs 列表、模型选项查询不刷新使用时间；
  新推理/分析、preflight、tokenize、实际结果数据读取会刷新时间。
- 收到异步任务 ID 后持久记录，HTTP 请求结束或浏览器关闭不代表任务结束。
- 新后端优先检查 /api/runtime 的全局忙闲状态，并用 /api/runtime/drain 防止回收时提交新任务。
- 旧后端没有该接口时，查询本 gateway 记录的 /api/jobs/{id}，有排队/执行任务就不停止；
  首次确认任务结束后再开始空闲计时。该路径最低保留 30 秒收尾间隔，短于 30 秒的阈值不立即杀任务。
  旧 API 完成状态可能包含大结果，此回查仅为确保安全；有 runtime 接口时不必传输该结果。
- 旧后端忙闲判断只能覆盖经此 gateway 提交且拿到 ID 的任务，不支持在容器里额外手动跑 GPU 脚本，
  也无法发现升级前已运行却没被跟踪的任务；升级/接管前先等这些任务结束。
- 成功请求没拿到模型任务 ID、状态查询失败、任务消失、未知状态等情形均不盲目回收，原因记入 idle_error。
- 明确管理的 job ID 必须与 /status 一致。发现同名 ID 已变或名称不唯一，不发送 /kill。
  HTTP 服务丢失追踪记录时也不把它当作任务已停止，不会盲目重复提交新 job，需先核对平台。
  /kill 只有名称参数，无法跨服务实现原子的 compare-and-stop；请为该后端使用专用唯一名称，
  不要在控制器之外同时替换同名任务。本版本支持单个 gateway 进程（现有启动脚本默认 workers=1）；
  不要让多个独立前端管理同一名称，多个实例应使用不同 job 名和 control 目录。
- /kill 超时或结果不确定时不重试，不自动提交替代任务。只查询 /status 等待确认；
  超过 180 秒未确认会显示诊断。HTTP 200 + exit_code=0 只是停止命令成功，不等同平台 GPU 已释放。
- /submit 失败（包括 HTTP 错误、超时、非零退出码、后端启动失败）后不再保留提交保护标记，
  下一次用户请求允许重试；旧的 pending/uncertain 标记也不需要手动清理。每次仍先查 /status，
  有同名活动任务则复用/等待，不重复提交；停止阶段、身份变化等独立保护不变。
  不在后台循环重试。请求超时但任务已创建且状态尚未可见时，重试可能产生重复任务，这是此策略的已知风险。
- 下次实际推理/分析请求自动通过 /submit 重新启动并等待 API/FRP；不会仅因浏览器状态轮询重新申请 GPU。
- 结果/权重必须放在九鼎持久存储。停止 job 不会替你保存容器临时目录。

## 查看与测试

```bash
curl --noproxy '*' -sS http://127.0.0.1:8082/api/deployment
docker logs --since 5m safelens-frontend-v8
curl --noproxy '*' --max-time 15 -sS http://127.0.0.1:8090/status
```

部署状态增加 submitTransport、backendJobName、idleTimeoutSeconds、idleForSeconds、
trackedPendingTasks、managedByGateway 和必要时的 idle_error。
接管现有 job 需等首次监控检查（最多约 30 秒），然后从接管时起重新计时。
日志出现 HTTP jrun /kill 后，/status 最终为 Stopped 等终止状态才算释放确认。
刷新网页/GET deployment 不会延长计时；测试模型长任务时应保持 Running、不出现 kill。
下一次正常 POST /api/jobs/prompt（不要 submit_only）应看到重新 /submit。

## 持久镜像（可选）

临时 docker cp 的代码在删除容器后会丢失。可基于已存在镜像增量构建，不下载大依赖：

```bash
cd safelens-http-idle-release
docker build --pull=false --network=none --build-arg BASE_IMAGE=safelens-explorer-frontend:split-v8-idle-control -t safelens-explorer-frontend:http-lifecycle-v1 .
```

新镜像仍需同样的 /control 配置与数据卷、原环境变量及显式 run_frontend.py 启动命令。
现有容器的手动修改不会自动进入基镜像；本补丁在现有容器安装时会保留其代码，
而重新构建只能保留基镜像已有内容。不要 commit 带凭证的运行容器。
回滚可恢复 gateway.py.before-http-lifecycle 并重启；禁用自动释放只需 idle_timeout=0。

测试在本地模拟 HTTP 服务完成，未连接用户真实 jrun 平台或停止真实 GPU job。
覆盖提交-忙闲-停止-重启、提交失败后重试、kill 名称参数及超时不重发、状态/ID保护、重启后的任务跟踪等。
