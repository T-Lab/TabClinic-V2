# TabClinic

**An interactive system for continual data quality assessment.**

TabClinic lets users upload tabular data, construct executable decision trees
with their own language-model API, inspect cell-level execution paths and review
detected errors. New data is checked by both existing and newly constructed
trees, while completed assessments remain unchanged.

## Demonstration

[Watch the 1 min 08 s screencast](docs/demo/tabclinic-walkthrough.mp4) · [Download the MP4](https://raw.githubusercontent.com/T-Lab/TabClinic-V2/main/docs/demo/tabclinic-walkthrough.mp4)

The screencast opens with CSV upload in the public release, then follows the
Hospital benchmark case reported in the paper. Across two 500-row sources, the
report records 577 detections. On the second source, 14 errors are found only
by added checks and 17 only by existing checks. The walkthrough traces one
hospital-name error to its spelling check and examines a measure code missed by
both ensembles. It includes English narration and on-screen captions.

| Upload a CSV and an optional reference | Inspect the first 500 records |
| --- | --- |
| [![CSV upload with an aligned reference file](docs/demo/upload.png)](docs/demo/upload.png) | [![First Hospital assessment with 287 detected errors](docs/demo/first-assessment.png)](docs/demo/first-assessment.png) |
| **Compare detections on the second source** | **Trace the decision for a hospital name** |
| [![Comparison showing 276, 273 and 290 detections for existing, added and combined checks](docs/demo/detection-contributions.png)](docs/demo/detection-contributions.png) | [![Expanded decision tree and spelling evidence for row 33](docs/demo/decision-path.png)](docs/demo/decision-path.png) |

## Run locally

Requires Python 3.10 or later and a modern browser.

```sh
git clone https://github.com/T-Lab/TabClinic-V2.git
cd TabClinic-V2
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python tabclinic_app.py
```

On Windows, activate the environment with `.venv\Scripts\activate`.
Open **http://127.0.0.1:8767**. Another port can be selected with `--port 8777`.

To enable graph neural network (GNN) nodes, install the additional dependency:

```sh
python -m pip install -r requirements-hybrid.txt
```

The application runs on the local computer and binds to the loopback interface.
There are no external UI scripts, fonts or analytics.

## Assess a dataset

1. Open **Model settings**. Select OpenAI, DeepSeek, or an OpenAI-compatible
   endpoint; enter its API base URL, model ID and your API key. The endpoint
   should support `/chat/completions` with JSON output. Use the model ID supplied
   by your provider. Choose rule nodes, or rule and GNN nodes if installed.
2. Select **Add data** and upload a UTF-8 CSV with a header. An optional clean
   reference must contain exactly the same columns and aligned rows.
3. Select **Run assessment**. TabClinic samples rows, asks the configured model
   to construct checks, evaluates the resulting trees and aggregates their votes.
4. Use **Browse errors** or **Cell Inspector** to inspect a cell. Expand tree
   nodes with **+**, select a node to see its executable function and branch
   outcome, and switch trees to compare decisions.
5. Select **Update report** to include the completed source. Confirm or dismiss
   detections, add review notes and export the report.
6. Use **Add data** for another source with the same column names and order.
   The next assessment evaluates both the existing and added checks.

**New workspace** starts a separate dataset; existing workspaces remain available
in **More**. Uploads support quoted fields, newlines and an optional UTF-8 BOM.
Each source is limited to 12 MB, 100 columns and 50,000 cells. A workspace supports
up to 50 trees across its included sources.

## Assessment and incremental behavior

The default sample is 10% of rows, with a minimum sufficient to allocate one row
per requested tree. Sampling is seeded and without replacement; sample rows are
split into disjoint tree partitions. The default is five trees per source,
bounded by the number of available rows. Sample size and tree count are editable
under **Model settings → Assessment options**.

Each tree uses rule nodes, optional GNN nodes, and Error/No error leaves. Rule
nodes run a restricted Python data-check language. GNN nodes use two layers of
edge-aware GraphSAGE over a row/column bipartite graph, trained from branch
labels in the model-generated sample paths. Both node types expose the executed
path. Unsupported code, inconsistent sample paths and incomplete responses fail
the assessment; they are not converted into successful or clean predictions.
Typo checks are available as a rule-node function using only that tree's sample.

For incoming data, the historical ensemble contains trees from included sources;
the new ensemble contains trees constructed for the incoming source. Each
ensemble applies Dawid–Skene EM independently on that source. The final error
set is the union of the two ensemble error sets. **Detection Contributions**
shows errors found exclusively by existing or added checks. Earlier source
predictions are retained. Each ensemble's probability is reported separately;
the error-set union has no synthetic confidence value.

Clean reference files are used only to calculate evaluation metrics and display
reference values. They are never sent to the model or used as GNN training
labels. Without a reference, detection and inspection remain available while
precision, recall and F1 stay unavailable. Across sources with partial reference
coverage, metrics use only referenced cells. Analyst reviews are stored separately
and do not alter reference labels, original values or model predictions.

This distribution constructs checks from the user's data and configured model.
LLM-generated checks and their sample labels can be wrong; results depend on the
data, sample, model and node configuration. The implementation uses seeded row
sampling and a stable SHA-256 value encoder. Experimental datasets and saved
benchmark predictions are not redistributed.

## Credentials and local data

API keys entered in **Model settings** remain in process memory for the current
application session. They are not written to configuration files, browser storage,
run records, logs or exports. **Clear API key** removes the configured key; a
restart also clears it. The server sends the key only to the configured provider,
and sampled rows are sent to that provider to construct trees. Reference files
remain local. Use a provider you trust for your dataset.

An environment variable can supply the key instead of entering it in the form:
`OPENAI_API_KEY`, `DEEPSEEK_API_KEY` or `TABCLINIC_API_KEY` for a custom endpoint.
Model and endpoint settings are still selected in the interface. The application
does not search for credential files or automatically read a `.env` file.

Uploaded data, final trees, node weights, predictions and reviews are stored
locally in `user_data/`, excluded from Git. Use `--store /path/to/workspaces` or
`TABCLINIC_DATA_DIR` to choose another directory. These files may contain private
dataset values; keep them outside a shared repository. Raw provider responses,
reasoning traces and development logs are not saved.

## Development

```sh
python -m unittest discover -s tests -v
python tools/check_release.py
```

Tests use a local HTTP fixture to exercise the complete API → tree induction →
assessment → incremental update → review/export flow, without paid API requests.
Optional GNN tests run when PyTorch is installed. Runtime-generated fixtures live
in temporary directories and are not included in the repository.

For the optional browser test, install Node.js and run:

```sh
npm install
npx playwright install chromium
npm run test:ui
```

Set `TABCLINIC_TEST_PYTHON` if the test should use a specific Python environment.

Source layout:

```text
tabclinic_app.py       application entry point
tabclinic/            model client, induction, rule/GNN execution, EM and workspace
tabclinic_static/     browser interface
tests/                automated checks
tools/check_release.py  publication-content and secret-pattern checks
```

## Attribution

TabClinic builds on the ForestED framework:
Mengqi Wang et al. *Ensembling LLM-Induced Decision Trees for Explainable and
Robust Error Detection*. KDD 2026, pp. 4963–4974.
[DOI: 10.1145/3770855.3817642](https://doi.org/10.1145/3770855.3817642).

The original project's CC BY-NC 4.0 license is retained in [LICENSE](LICENSE).
This version reorganizes the application for user-supplied datasets and model
credentials, with real incremental assessment and editable inspection controls.
