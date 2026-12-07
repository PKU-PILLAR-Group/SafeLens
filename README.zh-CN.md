<h1 align="center">
  <img src="docs/assets/safelens-banner.svg" width="100%" alt="SafeLens">
</h1>

<p align="center"><strong>面向大语言模型安全与机制可解释性研究的本地工作台</strong></p>

<p align="center">
  <a href="./README.md"><img src="docs/assets/read-en.svg" height="32" align="middle" alt="Switch to English"></a>
  &nbsp;
  <a href="https://github.com/PKU-PILLAR-Group/SafeLens/actions/workflows/ci.yml"><img src="https://github.com/PKU-PILLAR-Group/SafeLens/actions/workflows/ci.yml/badge.svg?branch=main" align="middle" alt="main 分支持续集成状态"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.10%2B-356b87" align="middle" alt="Python 3.10 及以上版本"></a>
</p>

<p align="center">
  <a href="#快速开始">快速开始</a> ·
  <a href="#交互式分析">交互式分析</a> ·
  <a href="#数据集评测">数据集评测</a> ·
  <a href="#python-接口">Python 接口</a> ·
  <a href="#指南与示例">指南与示例</a>
</p>

用 SafeLens 分析一段模型回答，可以从一个输出 token 入手，逐层查看注意力头、MLP 神经元和残差流。在 Explorer 里，你可以改变某处的激活值，比较干预前后的回答。需要分析整批数据时，可以在 Python 或命令行中运行探针、监控和归因方法，为每个样本生成一份结构化报告。

## 快速开始

克隆仓库，并用 Python 3.10 或更高版本创建虚拟环境。Windows PowerShell 的激活命令是 `.\.venv\Scripts\Activate.ps1`。

```bash
git clone https://github.com/PKU-PILLAR-Group/SafeLens.git
cd SafeLens
python -m venv .venv
source .venv/bin/activate
```

在仓库根目录任选下面一种方式开始。

### 查看已有的模型运行记录

```bash
python -m pip install -e ".[explorer]"
safelens explorer --artifact-root outputs/local-explorer --no-browser
```

打开 <http://127.0.0.1:7860/explorer>。内置的 `sshleifer/tiny-gpt2` 记录包含 20 个输入 token 和两层模型激活。页首热力图展示的就是这次运行中第 0 层的 MLP 激活值。

选中位置 10 的 `break`，再打开 **Attention**，选择一个注意力头，就能看到它给前面各个位置分配的注意力权重。Python 查看器可以直接读取已保存的激活值。[内置运行数据](apps/local_explorer/src/realRunData.ts)

### 运行一次安全扫描

```bash
python -m pip install -e .
safelens validate --config examples/config.yaml
safelens run --config examples/config.yaml
```

示例使用模拟模型和基于关键词的检测方法。命令会在当前目录写入 `safety_scan.json`，并打印以下摘要。

```json
{
  "samples_scanned": 2,
  "flagged_count": 1,
  "max_risk_score": 1.0
}
```

两条输入、风险阈值，以及将第二条样本标记为有风险的检测方法，都可以在这份 YAML 配置中找到。要沿用这些设置扫描自己的样本，可以给 `safelens run` 加上 `--input-jsonl path/to/samples.jsonl`。[示例配置](examples/config.yaml)

## 交互式分析

在 **Chat** 里，每条回答下方都有一组分析工具。下图追踪的是 Qwen2.5-7B-Instruct 的输出 token `Hello`。热力图的每一列对应一个 token，每一行对应第 27 层的一个神经元。选中神经元并调整激活倍率，就可以对比干预前后的输出。

<p align="center">
  <a href="docs/assets/chat-analysis.png"><img src="docs/assets/chat-analysis.png" width="820" alt="Qwen2.5 对话的 Neuron 面板，热力图按 token 展示第 27 层 MLP 神经元的正负激活值"></a>
</p>

| 想回答的问题 | 对应工具 |
| --- | --- |
| 哪些输入影响了某个输出 token？ | **Attribute** 为选定的回答 token 计算积分梯度归因。**Attention** 展示各注意力头关注的输入位置及其权重。 |
| 改变一个神经元或特征会怎样？ | **Neuron** 缩放单个 MLP 神经元的激活。**SAE** 使用与模型匹配的稀疏自编码器字典，找出活跃特征，并对其进行放大或消融。 |
| 某个组件会影响预测吗？ | **Patch** 把原始输入的指定激活值移植到受扰动输入的对应位置。**Steer** 注入引导向量，再比较生成结果。 |
| 同一位置的表征如何随层数变化？ | 独立 Explorer 的 **Residual** 视图展示各层投影到词表后的预测。聊天中的 **Explain** 可在匹配的模型权重和层上用 NLA 或 J-Lens 解读表征。 |

<details>
<summary><strong>查看 token 时间线与残差流</strong></summary>

<p>在独立 Explorer 中选中一个 token 和一层，就可以检查对应的数值和缓存键。固定多个选择后可以并排比较。运行记录库（Run Library）还可以打开 <code>--artifact-root</code> 所指定目录中的 <code>*.explorer.json</code> 文件。</p>

<p align="center">
  <a href="docs/assets/explorer-overview.png"><img src="docs/assets/explorer-overview.png" width="820" alt="内置 tiny-GPT-2 记录，时间线选中了位置 10 的 token，下方展示两层残差流的投影"></a>
</p>

</details>

### 从源码启动当前版本的工作台

要使用图中的聊天热力图和历史评测对比功能，请先用 Node.js 22 构建一次当前前端，再在同一 Python 环境中安装模型依赖并启动或重启 Explorer。服务会读取 `apps/local_explorer/dist`，通过同一个端口提供界面和 API。

```bash
npm ci --prefix apps/local_explorer
npm run build --prefix apps/local_explorer
python -m pip install -e ".[explorer,models]"
safelens explorer --artifact-root outputs/local-explorer --no-browser
```

聊天入口是 <http://127.0.0.1:7860/>。模型任务在 CUDA 可用时使用 GPU，其余情况使用 CPU。本地模型路径、设备选择和权重访问方式见 [Explorer 安装与配置指南](docs/explorer_setup.md)。

<details>
<summary><strong>安装可选的分析方法</strong></summary>

`attribution` 安装归因库 Captum，`sae` 安装 SAE Lens，`nla` 用于加载自然语言自编码器权重。`modelscope` 提供魔搭模型下载，`viz` 为 Notebook 提供 CircuitsVis 可视化。需要全部功能时，运行下面两条命令安装依赖和指定版本的 J-Lens，然后重启 Explorer。

```bash
python -m pip install -e ".[explorer,models,modelscope,sae,attribution,nla,jlens,viz]"
python -m pip install "jlens @ https://codeload.github.com/anthropics/jacobian-lens/tar.gz/581d398613e5602a5af361e1c34d3a92ea82ba8e"
```

SAE、NLA 和 J-Lens 都需要与模型及层相匹配的权重。Gemma-2-9B-it 的 Neuronpedia 预设使用第 9、20、31 层的 Gemma Scope 字典。[Gemma Scope 指南](docs/gemma_scope_intervention.md) · [NLA 研究笔记](docs/nla_research.md)

</details>

<details>
<summary><strong>用 Docker 运行查看器</strong></summary>

镜像在构建时编译前端，并安装查看器和 API。下面的命名卷可在容器重启后保留服务端的运行记录。

```bash
docker build -t safelens-explorer .
docker run --rm -p 127.0.0.1:7860:7860 \
  -v safelens-data:/data safelens-explorer
```

</details>

## 数据集评测

**Dataset Test** 使用内置的 `final_300` 基准，在 `google/gemma-2-9b-it` 上比较均值引导（Mean steering）与主成分引导（PCA steering）。基准包括 100 道推理题、100 道 TruthfulQA 真实性问答题和 100 条安全请求。安全回答默认由 `google/gemma-3-27b-it` 评判，也可以通过 `SAFELENS_DATASET_JUDGE_MODEL` 指定其他可访问的指令模型。[基准数据](src/SafeLens/data/benchmarks/safelens_final_300.json) · [评测模型与裁判模型配置](docs/explorer_setup.md)

SafeLens 先运行基线，只对基线失败的样本施加干预。每项任务的**修复率**等于成功修复数除以基线失败数。如果某项已评测的任务没有基线失败样本，该项计 100%。三项任务都经过评测、所有样本均无报错，且三项修复率的算术平均值**严格高于 60%** 时，本次运行才达到基准阈值。

选中两次已保存的运行，可以按任务比较修复率，也可以逐条查看哪些样本的结果发生了变化。单次评测结果支持导出为 JSON 或 CSV，两次运行的逐样本对比可导出为 CSV。

<details>
<summary><strong>查看两次评测的对比示例</strong></summary>

<p align="center">
  <a href="docs/assets/dataset-comparison.png"><img src="docs/assets/dataset-comparison.png" width="820" alt="两次 Gemma-2-9B-it 评测的对比界面，列出各项任务的修复率和逐样本结果变化"></a>
</p>

</details>

## Python 接口

运行 YAML 配置会得到一个 `RunReport`，其中每条样本对应一份 `SafetyReport`。报告包含风险分数、作为证据的 token 索引、探针结果、监控信号和归因结果。FlagSafe 适配器可将报告转换成带有 `ALLOW` 或 `BLOCK` 动作的策略数据。

```python
from SafeLens.adapters import FlagSafeAdapter
from SafeLens.pipelines import run_from_config

report = run_from_config("examples/config.yaml")
for sample in report.reports:
    print(sample.sample_id, sample.flagged, sample.evidence_tokens)

rules = FlagSafeAdapter.to_flagsafe_batch(report.reports)
```

`model.source` 可设为 `dummy`、`local`、`huggingface`、`modelscope`、`qwen3_dense` 或 `transformer_lens`。探针、监控和归因方法通过模型封装访问受支持的钩子。例如，`layer_0.resid_post` 和 `blocks.0.hook_resid_post` 指向同一个残差流位置。下载权重前即可通过命令行查询适配器的能力。

```bash
safelens models list-supported
safelens inspect-model --model Qwen/Qwen3-8B --json
safelens schema --kind run-report
```

<details>
<summary><strong>运行架构与结果格式</strong></summary>

```mermaid
flowchart TD
    cli["命令行或 Python + YAML"] --> runner["PipelineRunner"]
    ui["Chat 或 Explorer"] --> jobs["生成与分析任务"]
    runner --> runtime["模型封装、钩子与激活缓存"]
    jobs --> runtime
    runner --> report["RunReport 内含逐样本 SafetyReport"]
    jobs --> artifact["*.explorer.json"]
```

可以用 `ActivationCache` 按名称读取激活值，用 `PatchSpec` 指定替换或叠加的干预。要在多条流水线中复用自己的方法，可实现 `BaseProbe`、`BaseMonitor` 或 `BaseAttributor`，注册方法名后在 YAML 中选用。[方法注册机制](docs/api/registry.md) · [核心接口](docs/api/core.md)

</details>

## 指南与示例

| 想做什么 | 相关资料 |
| --- | --- |
| 配置扫描或接入扫描结果 | [YAML 配置说明](docs/configuration.md) · [配置示例](examples/) · [JSON Schema](schemas/) |
| 分析模型激活 | [支持的模型](docs/supported_models.md) · [Qwen3 Dense 钩子](docs/guides/qwen3_support.md) · [激活缓存](docs/api/hooks.md) · [激活替换](docs/api/patching.md) |
| 运行 Notebook | [Qwen3-0.6B 功能导览](examples/qwen3_0_6b_full_feature_tour.ipynb) · [归因方法](examples/attribution_methods.ipynb) · [NLA 可视化](examples/nla_interactive_visualization_showcase.ipynb) |
| 扩展 SafeLens | [添加探针](docs/guides/add_probe.md) · [添加监控器](docs/guides/add_monitor.md) · [添加模型适配器](docs/guides/add_model_adapter.md) · [前端开发](apps/local_explorer/README.md) |

SafeLens 是 PKU-PILLAR-Group 开发的研究项目，目前处于 **Alpha 阶段**，采用 MIT 许可证。[文档站点](https://pku-pillar-group.github.io/SafeLens/) · [贡献指南](CONTRIBUTING.md) · [引用信息](CITATION.cff) · [许可证](LICENSE)
