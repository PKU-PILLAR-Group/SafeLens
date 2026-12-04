# 最小 GPU 后端离线构建包

## 内容与边界

Linux amd64，Ubuntu 24.04 LTS，Python 3.12，GPU PyTorch 2.7.1+cu126（CUDA 12.6）、
Transformers 5.8.0、Accelerate 1.11.0、SafeLens、FastAPI/Uvicorn、frpc 0.65.0、
openssh-server、tzdata。所有系统包、wheel 及 Ubuntu 基础镜像都在包内。

这是 text-only Explorer 的最小环境，支持普通生成、activation hooks、contrastive steering 和 patching。
不包含 vLLM、torchvision/torchaudio、SAE Lens、Captum/matplotlib、J-Lens、ModelScope、FLAS 训练依赖。
这些可选功能需要另行补齐对应依赖。模型权重、SAE/lens checkpoint 和平台凭证均未打包。
CUDA 运行库由官方 PyTorch/NVIDIA wheels 提供，没有 CUDA 编译工具链或 nvcc。
宿主机仍须提供 NVIDIA 驱动与 GPU 设备；此镜像不修改平台注入的 NVIDIA_*/CUDA_* 环境变量。

## 构建

在有可用 Docker daemon 的构建机：

```bash
tar -xzf safelens-explorer-backend-minimal-offline-20261021.tar.gz
cd SafeLens
bash deploy/explorer/build_backend_offline.sh
```

构建脚本先校验本地文件并导入基础镜像，然后使用 --network=none --pull=false 构建，
不执行 apt update、联网 pip 或模型下载。不需要构建机有 GPU。
本地 Docker 使用多阶段构建，最终镜像不保留下载 wheel 的镜像层，避免把约 3GB 安装包再次计入运行镜像。
这是服务器 docker build 后导入镜像的流程，不是平台网页的单阶段自定义构建流程。
requirements.lock 固定全部 Python 依赖；本地 SafeLens wheel 来自这份源码，而非同名 PyPI 包。

默认生成：safelens-explorer-backend:minimal-cu126-v1。
导出：dist/explorer-images/safelens-explorer-backend-minimal.tar。
可以通过 SAFELENS_BACKEND_IMAGE 设置目标镜像 tag。
GPU 依赖使离线包约 3GB；构建与导出建议预留至少 25GB 磁盘空间。

## 镜像入口与 jrun 命令

镜像没有自定义 ENTRYPOINT，默认严格使用平台示例：

```dockerfile
CMD ["/usr/sbin/sshd", "-D"]
```

默认运行只提供 SSH，不会自动申请 GPU 或连接 frp。为兼容这个默认 CMD，保留安装包生成的 host keys；
生产环境可由平台覆盖为实例自己的 host keys，SSH 登录公钥/认证信息同样由平台注入。

jrun 提交时使用 job.commands 显式指定实际服务，不依赖默认 CMD：

```yaml
commands:
  - /opt/venv/bin/python /opt/safelens/deploy/explorer/run_backend.py
```

run_backend.py 会：检查 CUDA 能否初始化；若平台尚未运行 SSH，启动 sshd；启动单 worker API；
启动 frpc provider。已有 SSH 进程由平台管理时不会重复启动。脚本通过自身绝对路径定位源码目录，
不依赖平台的当前工作目录。API/frpc/脚本自行启动的 sshd 任一退出会结束该 job。

## 上传

```bash
skopeo login --username chenjianhui97 docker.io
skopeo copy --retry-times 5 \
  docker-archive:dist/explorer-images/safelens-explorer-backend-minimal.tar \
  docker://docker.io/chenjianhui97/safelens-explorer-backend:minimal-cu126-v1
```

## 在前端容器配置并提交

本包的 deploy/explorer/jrun.backend-minimal.yaml 是与镜像配套的配置。
将它上传到已有前端容器，例如 /control/jrun.backend-minimal.yaml，然后在启动前端程序的会话配置：

```bash
export PATH="/opt/venv/bin:/platform-bin:$PATH"
export SAFELENS_JRUN_CONFIG=/control/jrun.backend-minimal.yaml
export SAFELENS_BACKEND_IMAGE=docker.io/chenjianhui97/safelens-explorer-backend:minimal-cu126-v1
export SAFELENS_EXPERIMENT_NAME=safelens-explorer
export SAFELENS_BACKEND_JOB_NAME=safelens-explorer-api
export SAFELENS_QUEUE=your-queue
export SAFELENS_ACCELERATOR_MODEL=your-platform-gpu-model
export SAFELENS_ARTIFACT_ROOT=/your/remote/persistent/explorer
export FRP_SERVER_ADDR=your-relay-host
export FRP_TOKEN='shared-token'
export FRP_SECRET_KEY='shared-stcp-secret'
```

这些变量必须在启动前端网关进程之前设置；已经运行的网关不会读取后来在其他 SSH shell 中 export 的变量。
前端仍需 airsctl 与 jrun 凭证。首次提交可手动测试：

```bash
mkdir -p /control
cd /control
jrun init
jrun queues --ids
jrun submit "$SAFELENS_JRUN_CONFIG" --dry-run
jrun submit "$SAFELENS_JRUN_CONFIG"
```

dry-run 会显示 envs，不要公开其中的密钥。确认后再启动前端网关，已跟踪的活动 job 会复用。
也可以不手动 submit，让前端的首次操作触发按需提交。

## 平台存储与权重

平台应挂载 artifact 和 model cache 的持久化存储。镜像默认 HF_HOME=/data/huggingface，
如果 /data 没有平台持久化挂载，请在 YAML envs 中改为实际共享目录。
SAFELENS_EXPLORER_ARTIFACT_ROOT 由 YAML 传入；修改前端本地路径不会自动挂到九鼎。
使用 gated 模型时在 YAML 中增加 HF_TOKEN（平台 Secret 或提交端环境变量），不要写死到镜像。
离线构建不代表运行时可凭空加载模型；首次运行仍需可用模型 cache 或允许从仓库下载。

## 部署检查

在九鼎后端容器内：

```bash
/opt/venv/bin/python /opt/safelens/deploy/explorer/smoke_backend.py --cuda
/opt/venv/bin/python -m pip check
curl http://127.0.0.1:7861/api/health
```

最小包不额外安装 curl；若环境没有 curl，用 Python：

```bash
/opt/venv/bin/python -c 'import urllib.request; print(urllib.request.build_opener(urllib.request.ProxyHandler({})).open("http://127.0.0.1:7861/api/health").read().decode())'
```

在前端容器检查同一地址 127.0.0.1:7861，是在检查 frpc visitor 经 frps 到后端的完整链路。
API 就绪不表示模型已经加载，实际生成任务会另行加载所选模型。

smoke_backend.py 使用随机初始化的微型 GPT-2，不下载模型，检查 forward、activation cache 与 steering。
--cuda 会额外验证真实 CUDA 设备。首次测试 CPU 可省略 --cuda。

验证限制：研发环境不允许 Docker namespace/mount，因此这里验证的是原始基础文件系统的离线安装和运行，
镜像最终 build 仍由你的 Docker 服务器完成；九鼎实际的 jrun/airsctl 提交还需平台凭证与资源权限。
