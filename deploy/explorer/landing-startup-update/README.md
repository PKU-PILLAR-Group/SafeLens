# SafeLens 新主页 + 上轮启动/进度/Captum 更新（2026-11-13）

## 访问结构

端口映射保持不变：宿主机 `8082:8080`，FRP `3000:7000`。

- `http://前端宿主机:8082/`：新的 SafeLens 展示主页。
- 点击“立即试用”到 `/try`：原有 Chat / Explorer 交互主页。
- `/explorer`：分析工作台；`/dataset-test`：数据集测试。
- `/api/...`：原有 API，不改路径或端口。

如果外层已经把 `/interpretability/` 代理到 8082，公开访问对应为：

- `https://flagsafe.baai.ac.cn/interpretability/`
- `https://flagsafe.baai.ac.cn/interpretability/try`
- `https://flagsafe.baai.ac.cn/interpretability/api/...`

新页面使用本地 CSS/SVG，不加载第三方字体/CDN，不在展示主页请求模型 API。
点击试用也不会自动申请 GPU，实际推理/分析 POST 时才触发原有按需启动逻辑。
带 run/sample/view 等参数的旧根路径分析链接会转到同一挂载前缀的 explorer 页面。
工作台返回操作进入 /try；Chat 的品牌链接回到新展示主页。

参考页的深蓝、青紫渐变、技术流程视觉已用于 SafeLens 自身内容。没有复制参考站合作单位、
第三方 logo、联系信息或性能指标；可选 SAE/NLA/JLens 能力注明需对应后端依赖/资产。

## 已包含上轮内容

- 异步 POST deployment/start，轮询就绪后才提交真正任务，不以一个长 POST 等待九鼎启动。
- SSE 十秒心跳，断流后查询原任务 ID，不重复创建模型任务；取消等待不会延迟发出孤立任务。
- Captum 0.9.0 与约 25MB 的 CPython 3.12 / Linux amd64 离线依赖、后端增量 Dockerfile。
- 历史默认隐藏、分析瘦请求等已编译入新网页。
- 前端完整镜像构建使用最新 HTTP submit/status/kill 网关与提交失败可重试逻辑。

`PREVIOUS_STARTUP_STREAM.md` 是上轮详细说明的备份；网页安装与版本验证以本文为准。

## A. 更新现有 v8 前端容器：不重建镜像

先等待当前计算任务结束。在前端宿主机解压并备份网页：

```bash
tar -xzf safelens-landing-startup-update-20261113.tar.gz
docker cp safelens-frontend-v8:/usr/share/nginx/html ./safelens-web-before-landing
docker exec safelens-frontend-v8 mkdir -p /tmp/safelens-landing-update
docker cp safelens-landing-startup-update/frontend/gateway/. safelens-frontend-v8:/tmp/safelens-landing-update/
docker exec safelens-frontend-v8 /opt/venv/bin/python /tmp/safelens-landing-update/install_startup_gateway.py
docker restart safelens-frontend-v8
docker cp safelens-landing-startup-update/web/. safelens-frontend-v8:/usr/share/nginx/html/
docker exec safelens-frontend-v8 /opt/venv/bin/python /tmp/safelens-landing-update/install_landing.py
```

最后一个安装器只增加 nginx 的精确根路径主页规则，同时更新运行配置和启动模板，
保留现有 API proxy、client_max_body_size、timeout 等设置；备份文件后先 nginx -t，再 reload。
检测到不认识的自定义根路径配置会拒绝修改；nginx -t 失败会恢复原配置。
不要直接覆盖整份 nginx 模板或 gateway.py，以免丢掉你在当前容器里的本地调度修改。
这里的重启依赖原先 run_frontend.py 容器主命令，不是仅 sshd 模式。

验证：

```bash
curl --noproxy '*' -sS http://127.0.0.1:8082/ | head -n 12
curl --noproxy '*' -sS http://127.0.0.1:8082/build-info.json
```

网页标题应为“SafeLens · 大模型可解释性与安全干预平台”，build-info 应为
`landing-startup-stream-20261113`。浏览器强制刷新，再点击试用进入原界面。
如果宿主机新主页正常而公开域名仍旧，请检查外层 flagsafe-nginx 的代理/缓存；本包不修改其他容器。

修改当前容器后可继续使用，删除容器再创建会丢掉代码/网页修改。长期部署建议下面的派生镜像。

## B. 离线增量构建前后端镜像

已有完整 v8 前端（含 frps）和原 minimal/resident 后端镜像即可，不重新下载 Torch/CUDA。
web/ 已编译，构建镜像不需要 npm；source/ 是供审阅/覆盖现有仓库的增量源码，不是独立完整仓库。
在构建服务器执行，BASE_IMAGE 按实际已有标签替换：

```bash
cd safelens-landing-startup-update
docker build --pull=false --network=none --build-arg BASE_IMAGE=safelens-explorer-frontend:split-v8-idle-control -f Dockerfile.frontend -t safelens-explorer-frontend:landing-startup-v1 .
docker build --pull=false --network=none --build-arg BASE_IMAGE=harbor.baai.ac.cn/llm-safety-center/safelens-explorer-backend:minimal-cu126-v2 -f Dockerfile.backend -t harbor.baai.ac.cn/llm-safety-center/safelens-explorer-backend:startup-stream-v1 .
```

前端派生镜像烘焙新网页、最新网关与辅助模块、更新 nginx 根路由模板，检查 frps/frpc 可执行。
后端派生镜像补齐 Captum、SSE 心跳和归因依赖快速检查，构建时跑实际微型模型归因自检。
后端主体与上轮一致：如果已部署上轮 startup-stream-v1 且可用，本次不必再构建后端。
镜像默认仍是官方 SSH CMD；实际运行末尾继续指定 run_frontend.py（前端）和 jrun 配置中的
run_backend.py（后端），沿用原来的环境变量、端口和持久卷。

前端可按自己的仓库地址 tag/push，例如：

```bash
docker tag safelens-explorer-frontend:landing-startup-v1 harbor.baai.ac.cn/llm-safety-center/safelens-explorer-frontend:landing-startup-v1
docker push harbor.baai.ac.cn/llm-safety-center/safelens-explorer-frontend:landing-startup-v1
docker push harbor.baai.ac.cn/llm-safety-center/safelens-explorer-backend:startup-stream-v1
```

重新创建前端容器时继续挂载已有 /control 与 jrun 登录配置、传入之前的 runtime/control env 文件，
否则镜像不能猜测队列、凭证、缓存路径和 HTTP 服务地址。/control/jrun-http.json 中 transport=http
继续启用本地 jrun HTTP 服务，idle_timeout 保持原值。新镜像代码自带提交失败可重试，不需要再装重试包。
当前容器内手动改过的 jrun.yaml 不会自动进入派生镜像，请备份并挂载/恢复它；不要复制密钥到公开镜像。
后端镜像地址变更需改 jrun.yaml 或前端启动时的 SAFELENS_BACKEND_IMAGE，并启动新 job 才生效。
结果和模型仍需九鼎持久存储；本包不替你停止真实 job 或改变存储挂载。

宿主机重新运行示例：假定之前的两个 env 文件位于当前目录，实际路径按需修改。
先保存旧容器内的 YAML，再停止旧前端释放端口（不停止九鼎 GPU 后端）：

```bash
docker cp safelens-frontend-v8:/opt/safelens/deploy/explorer/jrun.yaml ./jrun.saved.yaml
chmod 600 jrun.saved.yaml
docker stop safelens-frontend-v8
docker run -d --name safelens-frontend-landing --restart unless-stopped --init --env-file ./safelens-runtime.env --env-file ./safelens-control.env -p 8082:8080 -p 3000:7000 -v safelens-control:/control -v safelens-jrun:/root/.jrun -v "$PWD/jrun.saved.yaml:/opt/safelens/deploy/explorer/jrun.yaml:ro" safelens-explorer-frontend:landing-startup-v1 /opt/venv/bin/python /opt/safelens/deploy/explorer/run_frontend.py
```

这里沿用原 named volumes；若你的旧实例用的是其他 volume 名称或绑定目录，必须照原挂载替换，
否则不能读取旧的 HTTP 配置和调度状态。使用 HTTP 服务时无需额外挂载 airsctl。

## C. 验证边界

本地验证了桌面/移动端布局、CTA、根路径与反向代理前缀跳转、API 路径、进入试用不发模型 POST，
以及原 Chat/Steering/归因/启动与断流恢复测试。静态生产预览模拟 nginx 的静态路由；
编码环境没有 Docker，实际 nginx -t、镜像构建和九鼎模型运行仍需部署侧验证。
字体优先使用用户浏览器的系统中文字体，包内没有额外下载字体或参考网站素材。
历史展示策略不是用户权限隔离，Captum/心跳也不保证 7B 模型计算一定很快。
