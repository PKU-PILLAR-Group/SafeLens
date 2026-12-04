# 临时端到端提交测试（不执行模型、不等待后端）

链路：curl 前端 8082/api/jobs/prompt?submit_only=1 → gateway → HTTP multipart
上传 Single.yaml → 宿主机 jrun 服务 8090/submit。它不调用前端容器里的 jrun/airsctl，
也不轮询平台状态、等待 FRP 或执行模型。普通无 query 的请求不变。

在前端宿主机解压补丁，然后执行（名字按实际替换）：

```bash
docker cp safelens-http-submit-test/http_submit_test.py safelens-frontend-v8:/opt/safelens/deploy/explorer/http_submit_test.py
docker cp safelens-http-submit-test/install_http_submit_test.py safelens-frontend-v8:/tmp/install_http_submit_test.py
docker exec safelens-frontend-v8 /opt/venv/bin/python /tmp/install_http_submit_test.py
docker restart safelens-frontend-v8
curl --noproxy '*' --max-time 150 -sS -i -H 'Content-Type: application/json' -d '{"model":"Qwen/Qwen2.5-7B-Instruct","prompt":"hello","maxNewTokens":8}' 'http://127.0.0.1:8082/api/jobs/prompt?submit_only=1'
```

前提是容器的主启动命令为 run_frontend.py。安装器会备份 gateway.py，支持 v7/v8；
不重建镜像、无新依赖、保留用户的其他修改。删掉容器后补丁不会保留。

使用现有 /opt/safelens/deploy/explorer/jrun.yaml。上传前在前端解析 YAML，
递归展开 $VAR 占位符，缺失变量则报 422，不进行提交；$$VAR 保留给服务的 jrun。
因此镜像、队列、模型路径、token 等环境变量必须在前端服务启动时就存在。

服务地址优先级：/control/jrun-submit-url.txt → SAFELENS_JRUN_SUBMIT_URL →
Linux 容器默认网关:8090/submit。默认方式适用于 jrun-server 发布到宿主机 0.0.0.0:8090。
容器内不能使用 127.0.0.1:8090 访问宿主机。需要指定地址时，在宿主机执行一行：

```bash
docker exec safelens-frontend-v8 /opt/venv/bin/python -c 'from pathlib import Path; Path("/control/jrun-submit-url.txt").write_text("http://实际可达地址:8090/submit")'
```

202 回执的 httpAccepted=true 只表示服务 HTTP 层接受且未明确返回失败；
platformJobVerified=false、inferenceStarted=false 始终明确显示本测试未验证平台/模型。
服务返回的 job_id/status 等少量字段会经脱敏后放入 serviceResponse。
实际是否创建任务还需看本地 jrun 服务日志或平台记录，不臆造未知服务的响应 schema。
该路径不修改正常 deployment 状态，所以 /api/deployment 不会因此自动变 ready。

请求会实际提交并可能申请 GPU。回执位于 /control/http-submit-test-receipt.json。
提交失败或超时后允许下一次请求再次尝试，不需要手动移走失败回执；不会后台循环重试。
成功接受后的重复请求仍返回 409，避免重复提交。超时后任务可能已创建但响应丢失，重试有重复申请风险。
本测试不将任务标记为 gateway 自有任务，不支持自动回收；测试结束后手动停止测试 job。

回滚：确认备份存在后，将 gateway.py.before-http-submit-test 复制回 gateway.py 并重启。
不要将含原始凭证的 YAML 或服务输出贴到聊天中。
