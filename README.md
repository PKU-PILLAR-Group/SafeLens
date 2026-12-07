<h1 align="center">
  <img src="docs/assets/safelens-banner.svg" width="100%" alt="SafeLens">
</h1>

<p align="center"><strong>A local workbench for LLM safety and mechanistic interpretability</strong></p>

<p align="center">
  <a href="./README.zh-CN.md"><img src="docs/assets/read-zh-cn.svg" height="32" align="middle" alt="切换到简体中文"></a>
  &nbsp;
  <a href="https://github.com/PKU-PILLAR-Group/SafeLens/actions/workflows/ci.yml"><img src="https://github.com/PKU-PILLAR-Group/SafeLens/actions/workflows/ci.yml/badge.svg?branch=main" align="middle" alt="CI status for main"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.10%2B-356b87" align="middle" alt="Python 3.10 or later"></a>
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#explorer">Explorer</a> ·
  <a href="#dataset-evaluation">Dataset evaluation</a> ·
  <a href="#python-api">Python API</a> ·
  <a href="#guides-and-examples">Guides and examples</a>
</p>

SafeLens lets you follow a model response from an output token back to its attention heads, MLP neurons and residual stream. In the Explorer, you can change an activation and compare the resulting generations. In Python or from the command line, you can apply probes, monitors and attribution methods across a dataset and get a structured report for each sample.

## Quick start

Clone the repository and create a Python 3.10+ environment. On Windows PowerShell, activate it with `.\.venv\Scripts\Activate.ps1`.

```bash
git clone https://github.com/PKU-PILLAR-Group/SafeLens.git
cd SafeLens
python -m venv .venv
source .venv/bin/activate
```

Choose either of the following from the repository root.

### Explore a recorded model run

```bash
python -m pip install -e ".[explorer]"
safelens explorer --artifact-root outputs/local-explorer --no-browser
```

Open the Explorer at <http://127.0.0.1:7860/explorer>. The bundled `sshleifer/tiny-gpt2` run has 20 input tokens and two layers. Its layer 0 MLP activations appear in the banner above.

Select `break` at position 10, then open **Attention** and choose a head to see how it attended to earlier tokens. The Python viewer reads the saved activations directly. [Bundled run data](apps/local_explorer/src/realRunData.ts)

### Run a safety scan

```bash
python -m pip install -e .
safelens validate --config examples/config.yaml
safelens run --config examples/config.yaml
```

The example uses a dummy model and keyword-based methods. It writes `safety_scan.json` in the current directory and prints this summary.

```json
{
  "samples_scanned": 2,
  "flagged_count": 1,
  "max_risk_score": 1.0
}
```

The YAML file defines both samples, the risk threshold and the methods that flagged the second sample. To scan your own rows with the same settings, pass `--input-jsonl path/to/samples.jsonl` to `safelens run`. [Example configuration](examples/config.yaml)

## Explorer

In **Chat**, each reply has its own analysis controls. The example below tracks the output token `Hello` in Qwen2.5-7B-Instruct. Each column in the heatmap is a token. Each row is a neuron in layer 27. Select a neuron and change its activation factor to compare the original and intervened outputs.

<p align="center">
  <a href="docs/assets/chat-analysis.png"><img src="docs/assets/chat-analysis.png" width="820" alt="Qwen2.5 chat with the Neuron panel open at layer 27, showing signed MLP activations by token"></a>
</p>

| Research question | Where to look |
| --- | --- |
| Which inputs contributed to a particular output token? | **Attribute** computes integrated gradients for a selected response token. **Attention** shows the source positions each head attended to. |
| What changes if I modify a neuron or a feature? | **Neuron** scales a single MLP neuron. **SAE** finds active sparse autoencoder features and lets you amplify or ablate them with a matching dictionary. |
| Does a component affect the prediction? | **Patch** restores selected activations from a clean run in a corrupted run. **Steer** injects a direction and compares the generated responses. |
| How does a representation change across layers? | **Residual** in the standalone Explorer shows layer-wise vocabulary predictions. **Explain** in Chat offers NLA and J-Lens readouts for compatible checkpoints and layers. |

<details>
<summary><strong>See the token timeline and residual stream</strong></summary>

<p>In the standalone Explorer, select a token and layer to inspect the underlying value and cache key. Pin selections to compare them. The Run Library also opens saved <code>*.explorer.json</code> artifacts from the directory passed to <code>--artifact-root</code>.</p>

<p align="center">
  <a href="docs/assets/explorer-overview.png"><img src="docs/assets/explorer-overview.png" width="820" alt="The bundled tiny-GPT-2 run with token 10 selected above its two-layer residual projection"></a>
</p>

</details>

### Run the current workbench from source

For the Chat heatmaps and saved dataset comparisons shown here, build the current frontend once with Node.js 22. Install the model runtime in the same Python environment, then start or restart Explorer. The service picks up `apps/local_explorer/dist` and serves the UI and API on one port.

```bash
npm ci --prefix apps/local_explorer
npm run build --prefix apps/local_explorer
python -m pip install -e ".[explorer,models]"
safelens explorer --artifact-root outputs/local-explorer --no-browser
```

Open Chat at <http://127.0.0.1:7860/>. Model jobs use CUDA when available and otherwise run on CPU. For local model paths, device selection and checkpoint access, see the [Explorer setup guide](docs/explorer_setup.md).

<details>
<summary><strong>Install the optional analysis methods</strong></summary>

The `attribution` extra supplies Captum, `sae` supplies SAE Lens, and `nla` supports natural language autoencoder checkpoints. `modelscope` adds a second model provider and `viz` adds CircuitsVis notebook views. For the full set, install the extras and the pinned J-Lens implementation, then restart Explorer.

```bash
python -m pip install -e ".[explorer,models,modelscope,sae,attribution,nla,jlens,viz]"
python -m pip install "jlens @ https://codeload.github.com/anthropics/jacobian-lens/tar.gz/581d398613e5602a5af361e1c34d3a92ea82ba8e"
```

SAE, NLA and J-Lens each need a checkpoint matched to the model and layer. Gemma-2-9B-it has Gemma Scope dictionaries at layers 9, 20 and 31 for its Neuronpedia presets. [Gemma Scope guide](docs/gemma_scope_intervention.md) · [NLA research notes](docs/nla_research.md)

</details>

<details>
<summary><strong>Run the viewer in Docker</strong></summary>

The image builds the frontend and installs the viewer and API. The named volume keeps server-side artifacts between launches.

```bash
docker build -t safelens-explorer .
docker run --rm -p 127.0.0.1:7860:7860 \
  -v safelens-data:/data safelens-explorer
```

</details>

## Dataset evaluation

**Dataset Test** compares Mean and PCA steering on `google/gemma-2-9b-it` using the bundled `final_300` benchmark. It contains 100 reasoning problems, 100 TruthfulQA faithfulness questions and 100 safety requests. Safety responses are graded by `google/gemma-3-27b-it` by default. Set `SAFELENS_DATASET_JUDGE_MODEL` to use another accessible instruction model. [Benchmark data](src/SafeLens/data/benchmarks/safelens_final_300.json) · [Model and judge setup](docs/explorer_setup.md)

SafeLens runs the baseline first and applies steering only to failed samples. Each task's **correction rate** is the number of repaired failures divided by its baseline failures. An evaluated task with zero baseline failures scores 100%. A run meets the benchmark threshold when the mean of the three task rates is **strictly above 60%**, all three tasks were evaluated and no sample reported an error.

Open two saved runs to compare task scores and see exactly which samples changed. Individual results export to JSON or CSV, and the sample-by-sample comparison exports to CSV.

<details>
<summary><strong>See a comparison of two saved runs</strong></summary>

<p align="center">
  <a href="docs/assets/dataset-comparison.png"><img src="docs/assets/dataset-comparison.png" width="820" alt="Two saved Gemma-2-9B-it runs compared by task correction rate and by sample outcome"></a>
</p>

</details>

## Python API

The YAML runner returns a `RunReport` with one `SafetyReport` per sample. Each report includes the risk score, evidence token indices, probe results, monitor signals and attributions. The FlagSafe adapter converts these reports into `ALLOW` or `BLOCK` policy payloads.

```python
from SafeLens.adapters import FlagSafeAdapter
from SafeLens.pipelines import run_from_config

report = run_from_config("examples/config.yaml")
for sample in report.reports:
    print(sample.sample_id, sample.flagged, sample.evidence_tokens)

rules = FlagSafeAdapter.to_flagsafe_batch(report.reports)
```

Set `model.source` to `dummy`, `local`, `huggingface`, `modelscope`, `qwen3_dense` or `transformer_lens`. The model wrapper exposes supported hooks to probes, monitors and attributors. For example, `layer_0.resid_post` and `blocks.0.hook_resid_post` name the same residual-stream site. You can check an adapter's capabilities before downloading weights.

```bash
safelens models list-supported
safelens inspect-model --model Qwen/Qwen3-8B --json
safelens schema --kind run-report
```

<details>
<summary><strong>Runtime and result formats</strong></summary>

```mermaid
flowchart TD
    cli["CLI or Python + YAML"] --> runner["PipelineRunner"]
    ui["Chat or Explorer"] --> jobs["Prompt and analysis jobs"]
    runner --> runtime["Model wrappers, hooks and activation cache"]
    jobs --> runtime
    runner --> report["RunReport with per-sample SafetyReports"]
    jobs --> artifact["*.explorer.json"]
```

Use `ActivationCache` to look up a named activation and `PatchSpec` to describe a replacement or additive intervention. To reuse a method across pipelines, implement `BaseProbe`, `BaseMonitor` or `BaseAttributor`, register it by name and select it in YAML. [Method registry](docs/api/registry.md) · [Core interfaces](docs/api/core.md)

</details>

## Guides and examples

| Goal | Resources |
| --- | --- |
| Configure a scan or integrate its output | [YAML configuration](docs/configuration.md) · [Example configurations](examples/) · [JSON schemas](schemas/) |
| Work with activations | [Supported models](docs/supported_models.md) · [Qwen3 Dense hooks](docs/guides/qwen3_support.md) · [Activation cache](docs/api/hooks.md) · [Activation patching](docs/api/patching.md) |
| Try a notebook | [Qwen3-0.6B feature tour](examples/qwen3_0_6b_full_feature_tour.ipynb) · [Attribution methods](examples/attribution_methods.ipynb) · [NLA visualization](examples/nla_interactive_visualization_showcase.ipynb) |
| Extend SafeLens | [Add a probe](docs/guides/add_probe.md) · [Add a monitor](docs/guides/add_monitor.md) · [Add a model adapter](docs/guides/add_model_adapter.md) · [Frontend development](apps/local_explorer/README.md) |

SafeLens is an **alpha research project** from PKU-PILLAR-Group, released under the MIT License. [Documentation site](https://pku-pillar-group.github.io/SafeLens/) · [Contributing](CONTRIBUTING.md) · [Citation](CITATION.cff) · [License](LICENSE)
