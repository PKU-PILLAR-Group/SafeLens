# 无网络构建前端镜像

当前离线包固定为 Linux amd64 + CPython 3.12 + Ubuntu 24.04 LTS，包含 sshd。包括：

- 官方 Ubuntu 基础镜像 Docker archive（本地 tag：safelens-offline/ubuntu:24.04）。
- 已编译的 Explorer 前端静态文件，不需要 Node/npm。
- Nginx、tzdata、openssh-server、Python/venv 及其所有缺失的 Ubuntu 包。
- SafeLens、jrun、FastAPI、Uvicorn、HTTPX 和传递依赖的 wheels。
- 官方 frp 0.65.0 发布包、控制网关、jrun/frp 配置和启动脚本。
- 基础镜像、离线依赖和整包的 SHA256 校验。

服务器仍需要已经安装并启动的 Docker，不需要安装 Python、Node 或 Go。

```bash
tar -xzf safelens-explorer-frontend-ubuntu-sshd-offline-20261021.tar.gz
cd SafeLens
bash deploy/explorer/build_frontend_offline.sh
```

使用专门的 `build_frontend_offline.sh`，不要使用原联网的 `build_images.sh`。
脚本先 docker load 基础镜像，然后 docker build --network=none --pull=false；不执行 apt-get update、
不下载 pip/npm 依赖、不拉 GitHub。默认镜像 tag：safelens-explorer-frontend:split-v3-ubuntu-sshd。

构建后导出：dist/explorer-images/safelens-explorer-frontend-offline.tar。
自定义公开仓库 tag 可在构建前设置 SAFELENS_FRONTEND_IMAGE。

## 无后端冒烟测试

```bash
docker run -d --name safelens-offline-smoke -p 127.0.0.1:8080:8080 \
  -e FRP_SERVER_ADDR=127.0.0.1 -e FRP_TOKEN=smoke-token -e FRP_SECRET_KEY=smoke-secret \
  safelens-explorer-frontend:split-v3-ubuntu-sshd
curl -f http://127.0.0.1:8080/
curl -f http://127.0.0.1:8080/api/deployment
docker logs --tail 50 safelens-offline-smoke
```

后端不在线时 backendHealthy=false 是正常结果。此测试不提交九鼎任务。
实际部署仍按 ON_DEMAND.md 配置 queue、image、FRP、平台凭证和 Linux airsctl 挂载。
实际运行改用只引用本地镜像、没有 build/pull 步骤的 Compose 配置：

```bash
docker compose --env-file your-config.env -f deploy/explorer/compose.offline.yaml up -d
```

其余 jrun login/status 操作也使用 compose.offline.yaml。
本离线包解决前端构建；运行时提交九鼎/连接 frps 仍需要网络。GPU 后端镜像和模型权重不在此离线包中。
默认同时运行 sshd，SSH 端口是 22；登录认证由平台配置。详见 UBUNTU_SSHD.md。
需要修改 UI 时，须在联网环境重建静态文件并重新生成离线校验文件；离线包使用打包时的前端产物。

验证记录：基于随包 Ubuntu 基础镜像提取的文件系统，已验证无软件源的 deb 安装、无索引 wheel 安装、pip check、
Python 导入、Nginx+网关+frpc 的无后端冒烟测试、sshd -t 和真实 SSH banner。由于研发 pod 禁止 namespace/mount，
这里没有执行 Docker build/docker run；离线脚本会在你的 Docker 主机完成这最后一步。
