# 固定构建依赖

在仓库根目录运行 `bash deploy/explorer/vendor/fetch.sh` 下载并校验两个归档。Docker build 不需要连接 GitHub 或 Go module proxy：

- `frp_0.65.0_linux_amd64.tar.gz`：frp 官方发布的 Linux amd64 二进制，含上游 LICENSE。
  来源：https://github.com/fatedier/frp/releases/download/v0.65.0/frp_0.65.0_linux_amd64.tar.gz
- `jrun-ab3530b1c4ea7e342f308399263d394b292f4c0e.tar.gz`：固定 commit 的上游源码。
  来源：https://codeload.github.com/AISafetyHub/jrun/tar.gz/ab3530b1c4ea7e342f308399263d394b292f4c0e

`SHA256SUMS` 固定归档内容，Docker 构建会检查。镜像限定 `linux/amd64`。
`npm ci`、pip/apt 和基础镜像下载仍需网络，并非完全离线构建。
需要重新准备归档时，在可访问 GitHub 的机器下载这两个地址并按 SHA256SUMS 检查，
然后把整个 vendor 目录复制到构建机；不需要在构建机安装 Go。
