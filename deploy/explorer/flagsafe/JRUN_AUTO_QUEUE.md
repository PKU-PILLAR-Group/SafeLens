# jrun v0.2.1 自动选队

FlagSafe 的 HTTP 调度模式通过 8090 上现有的 `/submit`、`/status`、`/kill` 服务提交九鼎任务。升级这个服务实际调用的 **jrun CLI**，保留 HTTP 服务及任务追踪目录。GitHub 仓库中的 `server/` 使用另一组 `/v1/...` 接口。

## 升级提交端

在运行 8090 服务的环境里安装固定版本。以下示例用独立 venv，避免覆盖旧 CLI。执行服务的账号需要保留原来的 HOME、九鼎凭据以及工作目录。

```bash
python3 -m venv "$HOME/.venvs/jrun-0.2.1"
"$HOME/.venvs/jrun-0.2.1/bin/python" -m pip install 'jrun @ git+https://github.com/AISafetyHub/jrun.git@7a8614da19bf8976fbf29ff15295a149ab063759'
"$HOME/.venvs/jrun-0.2.1/bin/python" -c 'from importlib.metadata import version; print(version("jrun"))'
"$HOME/.venvs/jrun-0.2.1/bin/jrun" queues
```

让 8090 服务在调用 `jrun` 时使用上面的二进制，例如更新服务的 PATH 或可执行路径。服务如在容器中运行，安装路径也要在该容器中可用。重新加载提交服务后，用 `/status` 核对原有 job 仍能查到。jrun v0.2.1 走平台 REST API，需使用当前服务账号可用的 AK/SK 或 token。

## 更新 FlagSafe 的 job 配置

新部署用同目录的 `jrun.yaml`。已有前端先升级提交端，然后在 93 执行：

```bash
docker exec -i safelens-frontend-v8 /opt/venv/bin/python - < deploy/explorer/flagsafe/enable_auto_queue.py
```

脚本读取前端实际使用的 YAML，备份后只设置 `job.resource_config.queue_name: auto` 和 `queue_category: dedicated`。如果 YAML 是单文件 bind mount，在 93 上的挂载源文件改这两项。镜像、GPU 型号与数量、FRP、启动命令和其他字段继续使用现有值。新配置在下一次提交时生效。

jrun 会在当前账号可用的专属队列中寻找满足型号与卡数要求的队列。没有能立即运行的资源时，仍可能进入平台排队。可让提交服务的运行账号在同一工作目录对已渲染的 YAML 执行 `jrun submit /path/to/rendered.yaml --dry-run` 检查落位。多队列可能在不同项目或项目集，确认候选队列能访问 Harbor 镜像和九鼎的模型及产物路径；必要时用 `project_set_name`、`project_name` 过滤。

## 使用闲时池或公共池

模型和卡数可以用列表指定多套接受的组合。仍需填 `jrun queues` 中显示的准确型号。示例：

```yaml
resource_config:
  queue_name: auto
  queue_category: [dedicated, idle]
  accelerator_model: [NVIDIA_A100-SXM4-40GB, NVIDIA_V100-PCIE-32GB]
  accelerator_count: 1
  cpu_cores: 8
  mem_gib: 64
  shared_mem_gib: 16
```

启用闲时池或公共池时移除现有的 `priority: medium`，由 jrun 按队列类别设置。允许公共池时，在 `job.run_options` 提供 `duration_hours`、`queue_priority_mode`、至少 50 个非空白字符的 `usage_desc`，以及 `jrun ownership` 查到的真实 `ownership` 审批事项 ID。公共池和闲时池仍受提交名额限制。

参考 [jrun v0.2.1 配置字段和自动落位规则](https://github.com/AISafetyHub/jrun/blob/v0.2.1/docs/config-reference.md#7-queue_name-auto-自动落位)。
