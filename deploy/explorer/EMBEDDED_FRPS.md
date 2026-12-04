# 前端容器内置 frps（v6）

只修改前端镜像，九鼎后端镜像及其 STCP 配置无需变化。
前端中的 run_frontend.py 一次启动 Nginx、网关、frps 和 frpc visitor，
若 SSH 尚未启动，也会启动 sshd；如果平台已经运行 SSH，则不会重复启动。

```text
浏览器 → Nginx:8080 → 网关:7862 → visitor:7861 → frps:7000
                                                   ↑
                                      九鼎已有 frpc → 后端 API:7861
```

frps 和 visitor 都在前端容器内；visitor 连接 127.0.0.1:7000，
九鼎 frpc 则连接 FRP_SERVER_ADDR:7000。不要把 FRP_SERVER_ADDR 设置为 127.0.0.1：
它必须是九鼎可访问的前端机器 IP/域名，提交 jrun 时传给远端。

**网络前提：九鼎必须能主动连接前端机器的 TCP 7000。**
Docker/平台须提供 TCP 7000 入口，并放行主机防火墙/安全组；仅有 Web URL 或 SSH 入口不够。
如果前端平台不支持这个入口，仅把 frps 安装进容器不能解决网络不可达问题。
端口固定为外部 7000 → 容器 7000，与现有后端配置匹配。

## 构建与上传

```bash
tar -xzf safelens-explorer-frontend-embedded-frps-offline-20261021.tar.gz
cd SafeLens
bash deploy/explorer/build_frontend_offline.sh
skopeo copy --retry-times 5 \
  docker-archive:dist/explorer-images/safelens-explorer-frontend-offline.tar \
  docker://docker.io/chenjianhui97/safelens-explorer-frontend:split-v6-embedded-frps
```

包内包含 Ubuntu 24.04、所有 deb/wheel、frpc/frps 和前端产物，构建无需网络。
镜像默认仍为 CMD ["/usr/sbin/sshd", "-D"]，没有自定义 ENTRYPOINT，保留 v5 的平台兼容方式。
不要重新运行额外的 frps 容器或旧的 frpc visitor，否则会争用 7000/7861。

## 已 SSH 进入前端容器

```bash
export FRP_SERVER_ADDR='九鼎可访问的前端机器IP或域名'
export FRP_TOKEN='与九鼎后端相同的token'
export FRP_SECRET_KEY='与九鼎后端相同的secret'
export SAFELENS_FRP_MODE=embedded
cd /opt/safelens
nohup /opt/venv/bin/python deploy/explorer/run_frontend.py \
  >/tmp/safelens-frontend.log 2>&1 &
```

仍需在这个会话设置 jrun 队列、后端镜像、持久化目录等变量，然后再启动网关。
一条命令启动所有前端服务，不需要手工另起 frps。
如果平台允许自定义任务启动命令，也可直接使用绝对路径的 Python 命令；默认开发环境仍先启动 SSH。

## 本地一次性启动测试

```bash
docker run -d --name safelens-v6-test \
  -p 127.0.0.1:8082:8080 -p 7000:7000 \
  -e FRP_SERVER_ADDR='九鼎可访问的这台服务器地址' \
  -e FRP_TOKEN=smoke-token -e FRP_SECRET_KEY=smoke-secret \
  safelens-explorer-frontend:split-v6-embedded-frps \
  /opt/venv/bin/python /opt/safelens/deploy/explorer/run_frontend.py
curl --noproxy '*' http://127.0.0.1:8082/api/deployment
docker logs --tail 100 safelens-v6-test
```

尚未部署后端时 backendHealthy=false 正常，前端 frpc visitor 能登录本地 frps。
九鼎后端启动后，在前端容器执行：

```bash
/opt/venv/bin/python -c 'import urllib.request; print(urllib.request.build_opener(urllib.request.ProxyHandler({})).open("http://127.0.0.1:7861/api/health").read().decode())'
```

返回 status=ok 表示 STCP 数据链路贯通。7861 只在容器 loopback，不向公网发布。
生产环境使用真实随机 token/secret，并尽可能限制 TCP 7000 的来源为九鼎出口 IP。
如仍希望使用外部中继，可设置 SAFELENS_FRP_MODE=external，此时只启动 visitor，不启动本地 frps。
