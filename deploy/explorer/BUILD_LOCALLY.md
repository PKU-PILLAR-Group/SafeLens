# 本地构建下载包

这是可构建的源码包，包含两个应用镜像及 frps 中继的全部构建上下文。
没有包含已构建镜像、模型权重、实验结果、账号凭证或 node_modules。

## 解压和构建

```bash
tar -xzf safelens-explorer-source-20261011.tar.gz
cd SafeLens
bash deploy/explorer/build_images.sh
```

先启动本机 Docker Engine / Docker Desktop。构建需要联网下载基础镜像、npm、pip 与 apt 依赖。
frp 官方二进制和固定版本 jrun 源码已经包含在 `deploy/explorer/vendor/`，构建时校验 SHA256，
不再执行 GitHub clone 或下载 Go modules。需要保留整个 vendor 目录。
脚本默认使用 linux/amd64，对应九鼎 GPU 节点；Apple Silicon 上会通过 Docker 模拟构建，可能较慢。
前后端均固定为 amd64，与包内的 frp 官方二进制匹配。
脚本使用 Bash 与 sha256sum，macOS 可在 Linux shell 中执行或安装 coreutils 后提供 sha256sum。

如果日志仍显示 `git clone ... frp.git` 或 `go build`，说明用的是旧版 Dockerfile；
请更新 Dockerfile 与 vendor 目录。新版构建只解压校验过的 frp 二进制。

结果位于 `dist/explorer-images/`：

```text
safelens-explorer-frontend.tar
safelens-explorer-backend.tar
SHA256SUMS
```

验证导出结果：

```bash
cd dist/explorer-images
sha256sum -c SHA256SUMS
```

## 部署

当前版本使用按需 GPU 后端，请优先按 [ON_DEMAND.md](ON_DEMAND.md) 配置。
镜像 tag 为 split-v2。前端现在包含本地 jrun 网关，需配置九鼎队列、后端镜像、持久化路径，
并挂载平台提供的 Linux airsctl 工具；不用先手动提交 GPU 后端 job。

按 [README.md](README.md) 顺序部署：

1. 在本地与九鼎都可达的地址运行 frps，中继 TCP 7000 可达。
2. 三端配置 FRP_TOKEN，两端 frpc 配置 FRP_SECRET_KEY 和 FRP_SERVER_ADDR。
3. 后端镜像上传九鼎可访问的 registry，使用 jrun.yaml 提交，并配置持久化挂载。
4. 本地导入 frontend.tar 后启动前端容器，浏览器访问 http://127.0.0.1:8080。
5. curl http://127.0.0.1:8080/api/health 验证整条隧道。

原开发环境已验证前端构建、API-only 测试和 STCP health 转发。
镜像本身仍需在你本地完成 Docker 构建与容器启动验证：九鼎 pod 不允许嵌套 namespace/mount。
