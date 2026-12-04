# v7 完整离线前端构建包

本包仅用于 Linux amd64。含 Ubuntu 24.04 基础镜像、离线 deb/wheel、编译好的网页、frpc 和 frps。
构建不联网；不包含账号、token、airsctl、模型或后端镜像。

```bash
tar -xzf safelens-explorer-frontend-v7-offline-20261104.tar.gz
cd SafeLens
bash deploy/explorer/build_frontend_offline.sh
```

镜像：`safelens-explorer-frontend:split-v7-embedded-frps`。
导出：`dist/explorer-images/safelens-explorer-frontend-offline.tar`。
Dockerfile：`deploy/explorer/Dockerfile.frontend.offline`。
构建阶段和导出前都会检查 frps/frpc 等文件与程序；失败则停止，不导出。

默认仍为官方 SSH 入口 `CMD ["/usr/sbin/sshd", "-D"]`，不会自动启动网页。
本地 Docker 测试可以显式指定启动全部服务（环境变量先用自己的原值设置）：

```bash
docker run -d --name safelens-frontend-v7 \
  -p 8082:8080 -p 3000:7000 \
  -e FRP_TOKEN -e FRP_SECRET_KEY -e FRP_SERVER_ADDR \
  -v safelens-control:/control -v safelens-jrun:/root/.jrun \
  safelens-explorer-frontend:split-v7-embedded-frps \
  /opt/venv/bin/python /opt/safelens/deploy/explorer/run_frontend.py
docker logs --tail 80 safelens-frontend-v7
curl --noproxy '*' http://127.0.0.1:8082/api/deployment
docker exec safelens-frontend-v7 /usr/local/bin/frps --version
```

端口冲突时先检查旧容器，不要重启 Docker 或删除其他服务。
只有平台按官方 SSH CMD 启动时，才需要进入容器后配置环境并手动运行 run_frontend.py。
需要自动提交 job 时，另传队列/镜像等 SAFELENS_* 变量和 airsctl、登录凭证。

前端 frps 与 visitor 均用容器内部 7000。九鼎连接前端外部 3000。
`jrun.yaml` 默认保留原配置；在其 `job.envs` 加 `FRP_SERVER_PORT: "3000"`，
并确保后端 frpc-provider.toml 已支持该环境变量。仅改前端不能改变旧后端的固定端口。
本地模型路径也可配置在该 YAML 的 job.envs；此文件位于前端而非后端。

推送（以 DockerHub 为例，也可换腾讯云仓库）：

```bash
skopeo login --username chenjianhui97 docker.io
skopeo copy --retry-times 5 \
  docker-archive:dist/explorer-images/safelens-explorer-frontend-offline.tar \
  docker://docker.io/chenjianhui97/safelens-explorer-frontend:split-v7-embedded-frps
```

重建后务必使用 v7 标签创建新容器。构建或拉取新镜像不会更新已经存在的旧容器。
