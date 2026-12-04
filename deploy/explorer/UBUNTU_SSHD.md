# Ubuntu + sshd 前端镜像

前端在线/离线镜像均改为 Ubuntu 24.04 LTS（满足 Ubuntu >= 20.04），
安装 tzdata、openssh-server、Nginx、Python 3.12 和 venv。应用与 jrun 装在 /opt/venv。

默认启动脚本同时管理 sshd、Nginx、frpc visitor 和本地部署网关。
启动时创建 /run/sshd，执行 ssh-keygen -A 并验证 sshd -t，然后以前台模式启动 sshd。
构建阶段删除 apt 安装时产生的 host keys，避免各实例共用 host keys。
镜像不包含账号密码或 authorized_keys；SSH 身份认证由平台配置/注入，沿用 Ubuntu 的 sshd 配置。

## 离线构建

使用新的 Ubuntu 离线包，不能混用此前 Debian 基础镜像和 .deb：

```bash
tar -xzf safelens-explorer-frontend-ubuntu-sshd-offline-20261021.tar.gz
cd SafeLens
bash deploy/explorer/build_frontend_offline.sh
```

脚本导入包内 Ubuntu 基础镜像，依赖完全来自 offline-ubuntu，仍使用 --network=none 构建。
修订版 Dockerfile 会先把校验过的 deb 复制到 /var/cache/apt/archives 再执行 --no-download，
避免干净基础镜像中出现 `Pathname to install is not absolute` 的 apt 缓存问题。
镜像 tag 为 safelens-explorer-frontend:split-v3-ubuntu-sshd。
Dockerfile 为 deploy/explorer/Dockerfile.frontend.offline。

## 检查

```bash
docker run -d --name safelens-ubuntu-test \
  -p 127.0.0.1:8082:8080 -p 127.0.0.1:2222:22 \
  -e FRP_SERVER_ADDR=127.0.0.1 -e FRP_TOKEN=smoke -e FRP_SECRET_KEY=smoke \
  safelens-explorer-frontend:split-v3-ubuntu-sshd
docker exec safelens-ubuntu-test cat /etc/os-release
docker exec safelens-ubuntu-test dpkg-query -W openssh-server tzdata
docker exec safelens-ubuntu-test /usr/sbin/sshd -t
curl --noproxy '*' http://127.0.0.1:8082/api/deployment
ssh-keyscan -p 2222 127.0.0.1
```

ssh-keyscan 能取到 host key 表明 sshd 已监听，不代表已配置登录凭证。
平台内需要配置容器 SSH 22 端口和 Web 8080 端口的访问入口；EXPOSE 本身不会发布端口。
使用镜像默认启动命令，并设置 FRP 环境变量；不要用仅启动 nginx 的命令覆盖它。
SAFELENS_SSHD_PORT 可修改容器内监听端口，默认 22。

## 上传

```bash
docker tag safelens-explorer-frontend:split-v3-ubuntu-sshd \
  chenjianhui97/safelens-explorer-frontend:split-v3-ubuntu-sshd
docker push chenjianhui97/safelens-explorer-frontend:split-v3-ubuntu-sshd
```

平台填写 docker.io/chenjianhui97/safelens-explorer-frontend:split-v3-ubuntu-sshd。
只有前端此次迁移为 Ubuntu；GPU 后端若被同一平台检查，也需要另行满足它的 Ubuntu/sshd 要求。
