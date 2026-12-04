# 请求瘦身与相关性能优化

## 改动和边界

1. 浏览器收到后端生成/读取的 run 后记录轻量身份信息。steering、归因、NLA、JLens、
   patching、SAE discovery 的提交只发送 run 身份、prompt/tokens/layers 和必要兼容信息，
   不再回传注意力矩阵、MLP 激活、logit lens、旧分析结果等大数组。
   不是严格只传两个 ID：保留小的身份字段，以兼容已有后端的 hydration 机制。
   本地导入/修改的 run、未知来源或身份改变的 run 仍使用完整请求，不误换成服务器数据。
   本地导入的超大 run 仍可能需要 nginx 配额；此更新不会无限提高服务器请求上限。
2. 后端生成的完整结果继续保存在后端。浏览器只同步保存轻量引用，避免每次将多 MB
   JSON 写入 localStorage 阻塞主线程/耗尽配额。已有旧归档不被清空，本地导入仍保留原保存路径。
   延续上个更新的策略：新访问默认没有历史，本次访问生成的数据可见。
3. 部署状态健康后 30 秒轮询，离线/启动中 3 秒；后台标签页暂停，恢复前台再查询；
   不重叠轮询；经典 API 返回 404 后停止该轮询。
4. 可选 gateway 更新：共享 HTTP 连接池；2 秒健康检查缓存并合并并发探测；连接失败
   立即失效缓存。不重放 POST。连接池不保存跨用户 cookie。
5. 可选后端更新：明确来自 generated/<runId>.explorer.json 的引用直接读取对应文件，
   避免每次扫描整个历史目录；普通查询仍保留原先索引顺序/重复 ID 处理。
   干预只补全一次源数据；各分析入口先补全再校验。显式引用丢失/身份改变明确报 404/409，
   不把残缺数据交给 worker。普通本地上传保留原兼容行为。

验证：合成请求 4,777,799 → 3,352 bytes（99.93% smaller），不是用户实际请求的测量值。
旧离线 wheel 的原版 API 已通过瘦请求补全验证；新 API 文件覆盖旧 wheel 后通过 API 测试。
模型数学实现未改，不承诺生成本身加速。网关/容器/真实平台网络性能仍应部署侧观测。

## A. 先只更新网页：无须重建或重启后端

前端宿主机执行，确认当前计算任务结束后再刷新浏览器：

```bash
tar -xzf safelens-performance-update-20261105.tar.gz
docker cp safelens-frontend-v8:/usr/share/nginx/html ./safelens-web-before-performance
docker cp safelens-performance-update/web/assets/. safelens-frontend-v8:/usr/share/nginx/html/assets/
docker cp safelens-performance-update/web/index.html safelens-frontend-v8:/usr/share/nginx/html/index.html
```

浏览器强制刷新后，先生成一个新 run，再执行 steering。Network Request Payload 的 run 应有
`_workspaceReference:true`，不再有 attentionHeads、mlpNeurons 等大数组。首次进入的旧浏览器
归档不会被错误标记为已知服务器数据；重新从服务器打开后才能瘦身。
用户原先那份约 4.3 MiB 请求的精确缩减量要以实际浏览器请求为准。

这个步骤兼容原有后端的补全接口，已经能获得请求瘦身、轻量浏览器归档和低频轮询的收益。
不更改 jrun/FRP/nginx 配置，不触碰 HTTP 提交测试模式。

## B. 可选：在现有 v8 前端应用网关补丁

安装器只更新连接/健康检查相关代码，不覆盖 start() 等提交逻辑，保留已装的 HTTP submit hook
和临时 airsctl bypass。未知代码版本检查失败则不写入；执行前会创建 gateway.py.before-performance。

```bash
docker exec safelens-frontend-v8 mkdir -p /tmp/safelens-performance-gateway
docker cp safelens-performance-update/gateway/. safelens-frontend-v8:/tmp/safelens-performance-gateway/
docker exec safelens-frontend-v8 /opt/venv/bin/python /tmp/safelens-performance-gateway/install_gateway_performance.py
docker restart safelens-frontend-v8
docker logs --tail 60 safelens-frontend-v8
```

重启按之前显式的 run_frontend.py 容器主命令恢复。若你容器只用 sshd 启动，需另行恢复前端服务。
SAFELENS_HEALTH_TTL 是可选网关缓存秒数，默认 2；设为 0 可禁用缓存（环境变量须在启动时传入）。
不必为了本次更新改变 jrun 配置、凭证或重新创建九鼎 job。

## C. 可选：增量构建新镜像

web 已编译，不需要 npm/apt/pip 下载。以本地已有镜像为 FROM，BASE_IMAGE 换成实际标签：

```bash
cd safelens-performance-update
docker build --pull=false --network=none --build-arg BASE_IMAGE=safelens-explorer-frontend:split-v8-idle-control -f Dockerfile.frontend -t safelens-explorer-frontend:performance-v1 .
docker build --pull=false --network=none --build-arg BASE_IMAGE=safelens-explorer-backend:minimal-cu126-v2 -f Dockerfile.backend -t safelens-explorer-backend:performance-v1 .
```

后端 Dockerfile 适用于之前 Python 3.12 /opt/venv 的 minimal 或 resident 镜像，只覆盖 API 文件，
不重装依赖、不改变模型 worker/sshd/FRP。更新后端需上传镜像、修改 jrun 镜像地址并启动新 job；
不是网页更新的必要步骤。Docker 在本次编码环境不可用，实际镜像构建由部署服务器执行。

派生镜像不会自动包含旧运行容器里手动修改的文件、凭证或挂载。保留现有部署参数和自定义配置。
不要 commit 已注入密钥的运行容器。对原镜像的后端组件不支持的算法，本次优化不新增算法依赖。

## 验证与未改项目

source/、tests/ 中附源码和测试。覆盖大请求缩减、不修改原对象、导入兼容、身份变化、
源文件丢失、直接查找、健康探测合并、连接池 cookie 隔离，以及聊天/steering/轮询浏览器行为。
原有前端 chunk/metadata 的 LRU 缓存和在途请求合并、后端 tokenizer LRU 已存在，不重复新增。
完成结果通过 SSE 返回整份 run、全量历史索引/首次大模型加载等仍有进一步优化空间；
本包没有重构这些接口，也没有改变历史展示之外的用户授权策略。
