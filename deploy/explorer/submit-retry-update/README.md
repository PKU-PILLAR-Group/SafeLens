# 提交失败后允许再次提交

适用于已安装 HTTP lifecycle/自动回收补丁的 v8 前端。只替换两个运行模块，
不覆盖 gateway.py、jrun.yaml、FRP、网页或 jrun HTTP 配置，不需重建后端镜像。

行为：
- /submit 返回 HTTP 错误、非零退出码、超时、无效响应，或后端启动失败后，下一次请求允许重试。
- 不再出现 Earlier HTTP submission is uncertain 的持久阻断；已有旧保护标记也无需手动删除。
- 每次仍先查询 /status，有同名活动任务则复用/等待，不重新申请。
- 不做后台无限重试；kill 的不确定结果、停止阶段、已拥有任务身份变化等保护保持不变。
- 临时 submit_only=1 测试的失败回执也允许重试，成功回执仍阻止重复提交。
- 网络超时可能发生在任务已经创建但状态尚未更新时，此策略可能重复创建任务；请关注平台实际任务列表。

宿主机安装（先等待当前计算任务结束）：

```bash
tar -xzf safelens-submit-retry-update-20261112.tar.gz
docker cp safelens-frontend-v8:/opt/safelens/deploy/explorer/jrun_http_lifecycle.py ./jrun_http_lifecycle.before-retry.py
docker cp safelens-frontend-v8:/opt/safelens/deploy/explorer/http_submit_test.py ./http_submit_test.before-retry.py
docker cp safelens-submit-retry-update/jrun_http_lifecycle.py safelens-frontend-v8:/opt/safelens/deploy/explorer/jrun_http_lifecycle.py
docker cp safelens-submit-retry-update/http_submit_test.py safelens-frontend-v8:/opt/safelens/deploy/explorer/http_submit_test.py
docker restart safelens-frontend-v8
```

然后发送一次正常推理请求。不要删除 /control，也不需要再执行清除保护标记的命令。
这个补丁不能替代服务端覆盖参数修复：如果 jrun-server 仍只执行 `submit ... --yes`，
重名记录仍可能触发交互并 Aborted。服务端需要终止状态下的 --overwrite / --status 参数。

修改只保存在当前容器，重建镜像时应将这两个文件 COPY 进去；包不含凭证或模型。
也可使用包内 Dockerfile 增量构建；BASE_IMAGE 必须是已集成 HTTP lifecycle 的前端镜像，
不能用未装生命周期 hook 的原始 v8 镜像单独代替首次安装。
