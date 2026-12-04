"""CSV workspaces, assessment jobs and persistent analyst reviews."""
from __future__ import annotations
import csv, hashlib, io, json, math, os, re, sys, threading, uuid, subprocess
from datetime import datetime, timezone
from pathlib import Path
from .llm import validate_config, public_config
ROOT = Path(__file__).resolve().parents[1]
MISSING = {"", "na", "n/a", "null", "none", "nan"}
LIMIT_CELLS = 50_000

def now():
    return datetime.now(timezone.utc).isoformat()

def uid():
    return uuid.uuid4().hex[:16]

def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))

def save_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    temp.replace(path)

def parse_csv(content):
    if not isinstance(content, str) or len(content.encode("utf-8")) > 12_000_000:
        raise ValueError("Upload a UTF-8 CSV smaller than 12 MB.")
    try:
        table = list(csv.reader(io.StringIO(content.lstrip("\ufeff")), strict=True))
    except csv.Error as exc:
        raise ValueError(f"Invalid CSV: {exc}") from exc
    if len(table) < 2:
        raise ValueError("CSV needs a header and at least one data row.")
    columns, rows = table[0], [r for r in table[1:] if r]
    if not columns or any(not c.strip() for c in columns) or len(set(columns)) != len(columns):
        raise ValueError("CSV column names must be non-empty and unique.")
    if not rows or len(columns) > 100 or len(rows) * len(columns) > LIMIT_CELLS:
        raise ValueError(f"Use 1–100 columns and at most {LIMIT_CELLS:,} cells per data patch.")
    for i, row in enumerate(rows):
        if len(row) != len(columns):
            raise ValueError(f"CSV record {i + 2} has {len(row)} fields; expected {len(columns)}.")
    return columns, rows

def csv_text(columns, rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(columns)
    writer.writerows(rows)
    return stream.getvalue()

def number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (ValueError, TypeError):
        return None

def metrics(cells):
    labeled = [c for c in cells if c["truth"] is not None]
    if not labeled:
        return None
    tp = sum(c["prediction"] == 1 and c["truth"] == 1 for c in labeled)
    fp = sum(c["prediction"] == 1 and c["truth"] == 0 for c in labeled)
    fn = sum(c["prediction"] == 0 and c["truth"] == 1 for c in labeled)
    tn = len(labeled) - tp - fp - fn
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "labeledCells": len(labeled),
            "precision": tp / (tp + fp) if tp + fp else 0,
            "recall": tp / (tp + fn) if tp + fn else 0,
            "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0,
            "fpr": fp / (fp + tn) if fp + tn else 0}

def overview(cells, columns):
    flagged = sum(c["prediction"] for c in cells)
    return {"rows": len(cells) // len(columns) if columns else 0, "cells": len(cells),
            "flagged": flagged, "flaggedRate": flagged / len(cells) if cells else 0,
            "metrics": metrics(cells), "byColumn": [
                {"column": col, "flagged": sum(c["prediction"] for c in cells if c["column"] == col)}
                for col in columns]}


class Workspace:
    def __init__(self, store=None):
        self.store = Path(store or os.environ.get("TABCLINIC_DATA_DIR", ROOT / "user_data"))
        self.store.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = threading.RLock()
        self.runs = {}
        self.config = {}
        self.job_active = False
        for manifest in self.store.glob("*/dataset.json"):
            data = read_json(manifest)
            changed = False
            for patch in data["patches"]:
                if patch["status"] in {"queued", "running"}:
                    patch.update(status="failed", stage="Interrupted", error="The application restarted. Run the assessment again.")
                    changed = True
            if changed:
                self.save(data)

    def capabilities(self):
        import importlib.util
        return {"hybridReady": importlib.util.find_spec("torch") is not None,
                "settings": public_config(self.config)}

    def configure(self, payload):
        with self.lock:
            if payload.get("forget"):
                self.config.clear()
            else:
                config = validate_config(payload, self.config)
                if config["nodeMode"] == "hybrid" and not self.capabilities()["hybridReady"]:
                    raise ValueError("Install requirements-hybrid.txt to use GNN nodes.")
                self.config = config
            return self.capabilities()

    def analyze(self, payload):
        with self.lock:
            data = self.load(payload["dataset"])
            patch = self.patch(data, payload["patch"])
            if patch["merged"]:
                raise ValueError("This assessment is already included. Add another source to continue.")
            if self.job_active or patch["status"] in {"queued", "running"}:
                raise ValueError("Wait for the current assessment to complete.")
            if not self.config.get("apiKey"):
                raise ValueError("Configure your model and API key in Model settings first.")
            existing = []
            for previous in data["patches"]:
                if previous["merged"]:
                    existing.extend(self.run(data, previous).get("newTrees", []))
            if len(existing) + self.config["treeCount"] > 50:
                raise ValueError("This workspace has reached its 50-tree limit. Create a new workspace.")
            patch.update(status="queued", stage="Preparing assessment", error="")
            self.save(data)
            self.job_active = True
            threading.Thread(target=self._live, args=(data["id"], patch["id"], dict(self.config), existing), daemon=True).start()
            return {"dataset": data["id"], "patch": patch["id"]}

    def _live(self, dataset_id, patch_id, config, existing):
        try:
            with self.lock:
                data = self.load(dataset_id)
                patch = self.patch(data, patch_id)
                patch.update(status="running", stage="Inducing checks and assessing data")
                self.save(data)
                columns, rows = self.table(data, patch)
                reference = self.table(data, patch, True)[1] if patch["hasReference"] else None
            request = {"config": config, "columns": columns, "rows": rows,
                       "reference": reference, "source": patch_id, "existing": existing}
            # API keys use an anonymous pipe, never command arguments, environment
            # variables, persisted job configs, logs or run exports.
            env = {k: v for k, v in os.environ.items() if k in {"PATH", "SYSTEMROOT", "LANG", "TMPDIR", "TEMP", "TMP"}}
            env["PYTHONPATH"] = str(ROOT)
            completed = subprocess.run([sys.executable, "-m", "tabclinic.worker"],
                input=json.dumps(request), text=True, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, cwd=ROOT, env=env, timeout=1800)
            try:
                result = json.loads(completed.stdout)
            except (ValueError, TypeError):
                raise ValueError("The assessment process stopped before returning results.") from None
            if completed.returncode or "result" not in result:
                raise ValueError(result.get("error", "The assessment could not be completed."))
            run = result["result"]
            run.update(model=config["model"], settings={k: v for k, v in public_config(config).items() if k != "configured"})
            with self.lock:
                data = self.load(dataset_id)
                self.store_run(data, self.patch(data, patch_id), run)
        except Exception as exc:
            if isinstance(exc, subprocess.TimeoutExpired):
                error = "The assessment exceeded 30 minutes. Reduce the data or sample size and retry."
            else:
                error = str(exc) if isinstance(exc, ValueError) else "The assessment could not be completed."
            error = error.replace(config.get("apiKey", "\x00"), "[redacted]")
            with self.lock:
                data = self.load(dataset_id)
                self.patch(data, patch_id).update(status="failed", stage="Assessment failed", error=error[:300])
                self.save(data)
        finally:
            config.clear()
            with self.lock:
                self.job_active = False


    def directory(self, dataset_id):
        if not re.fullmatch(r"[a-f0-9]{16}", dataset_id or ""):
            raise ValueError("Invalid dataset ID.")
        return self.store / dataset_id

    def load(self, dataset_id):
        return read_json(self.directory(dataset_id) / "dataset.json")

    def datasets(self):
        datasets = [read_json(p) for p in self.store.glob("*/dataset.json")]
        return {"datasets": [{k: d[k] for k in ["id", "name", "created"]} for d in sorted(datasets, key=lambda d: d["created"], reverse=True)]}

    def save(self, data):
        save_json(self.directory(data["id"]) / "dataset.json", data)

    def patch(self, data, patch_id):
        return next(p for p in data["patches"] if p["id"] == patch_id)

    def table(self, data, patch, clean=False):
        name = "clean.csv" if clean else "dirty.csv"
        return parse_csv((self.directory(data["id"]) / patch["id"] / name).read_text(encoding="utf-8"))

    def run(self, data, patch):
        run_id = patch.get("run")
        if not run_id:
            return None
        if run_id not in self.runs:
            self.runs[run_id] = read_json(self.directory(data["id"]) / patch["id"] / run_id / "run.json")
        return self.runs[run_id]

    def store_run(self, data, patch, run):
        run.update({"id": uid(), "created": now(), "inputHash": patch["inputHash"], "dataset": data["id"], "patch": patch["id"]})
        save_json(self.directory(data["id"]) / patch["id"] / run["id"] / "run.json", run)
        self.runs[run["id"]] = run
        patch.update({"run": run["id"], "status": "complete", "stage": "Assessment complete", "error": ""})
        self.save(data)

    def import_csv(self, payload):
        content = payload.get("dirtyContent", "")
        columns, rows = parse_csv(content)
        clean_content = payload.get("cleanContent", "")
        if clean_content:
            clean_cols, clean_rows = parse_csv(clean_content)
            if clean_cols != columns or len(clean_rows) != len(rows):
                raise ValueError("Clean reference must match every column and row; rows are aligned by position.")
        with self.lock:
            if payload.get("dataset"):
                data = self.load(payload["dataset"])
                if data["columns"] != columns:
                    raise ValueError("The file schema does not match this dataset's column names and order.")
                if any(p["status"] in {"queued", "running"} or not p["merged"] for p in data["patches"]):
                    raise ValueError("Assess and include the current source before adding more data.")
            else:
                data = {"id": uid(), "name": str(payload.get("name") or "Uploaded dataset")[:100], "columns": columns,
                        "created": now(), "patches": [], "reviews": {}}
            patch = {"id": uid(), "name": str(payload.get("batchName") or Path(str(payload.get("filename") or "Uploaded data")).name)[:100],
                     "rows": len(rows), "hasReference": bool(clean_content), "created": now(), "status": "ready", "merged": False,
                     "inputHash": hashlib.sha256(content.encode("utf-8")).hexdigest(), "filename": Path(str(payload.get("filename") or "upload.csv")).name}
            folder = self.directory(data["id"]) / patch["id"]
            folder.mkdir(parents=True)
            (folder / "dirty.csv").write_text(content, encoding="utf-8")
            if clean_content:
                (folder / "clean.csv").write_text(clean_content, encoding="utf-8")
            data["patches"].append(patch)
            self.save(data)
            return {"dataset": data["id"], "patch": patch["id"]}


    def state(self, dataset_id):
        with self.lock:
            data = self.load(dataset_id)
            result = {k: v for k, v in data.items() if k != "reviews"}
            result["patches"] = []
            merged = []
            for patch in data["patches"]:
                run = self.run(data, patch)
                result["patches"].append({**patch, "summary": overview(run["cells"], data["columns"]) if run else None,
                                           "engine": run["engine"] if run else None, "model": run.get("model") if run else None,
                                           "artifactSource": run.get("artifactSource") if run else None,
                                           "incremental": run.get("incremental") if run else None,
                                           "cases": run.get("cases", []) if run else [], "treeSummaries": run.get("treeSummaries", []) if run else []})
                if patch["merged"] and run:
                    merged.extend(run["cells"])
            result["summary"] = overview(merged, data["columns"])
            result["reviewCount"] = sum(r["decision"] != "pending" for r in data["reviews"].values())
            return result

    def merge(self, payload):
        with self.lock:
            data = self.load(payload["dataset"])
            patch = self.patch(data, payload["patch"])
            if patch["status"] != "complete" or not patch.get("run"):
                raise ValueError("Complete an assessment before adding this data patch to the report.")
            patch["merged"] = True  # Idempotent; local row IDs remain scoped to this patch.
            self.save(data)
        return self.state(data["id"])

    def cells(self, dataset_id, patch_id, flagged=True, column="", offset=0, limit=50, outcome=""):
        data = self.load(dataset_id)
        patch = self.patch(data, patch_id)
        run = self.run(data, patch)
        if not run or patch["status"] != "complete":
            return {"cells": [], "total": 0, "run": None}
        cells = [c for c in run["cells"] if (not flagged or c["prediction"]) and (not column or c["column"] == column)]
        if outcome:
            target = {"tp": (1, 1), "fp": (0, 1), "fn": (1, 0), "tn": (0, 0)}.get(outcome)
            if target is None:
                raise ValueError("Unknown benchmark outcome filter.")
            cells = [c for c in cells if (c["truth"], c["prediction"]) == target]
        cells.sort(key=lambda c: (c["row"], data["columns"].index(c["column"])))
        page = []
        for c in cells[max(0, offset):max(0, offset) + min(100, max(1, limit))]:
            key = f"{run['id']}:{c['row']}:{c['column']}"
            page.append({k: v for k, v in c.items() if k != "votes"} | {"review": data["reviews"].get(key, {}).get("decision", "pending")})
        return {"cells": page, "total": len(cells), "run": run["id"], "engine": run["engine"]}

    def cell(self, dataset_id, patch_id, row, column):
        data = self.load(dataset_id)
        patch = self.patch(data, patch_id)
        run = self.run(data, patch)
        if not run or patch["status"] != "complete":
            raise ValueError("This data patch has no completed assessment.")
        cell = next((c for c in run["cells"] if c["row"] == row and c["column"] == column), None)
        if cell is None:
            raise ValueError("Cell not found.")
        _, rows = self.table(data, patch)
        reference_row = self.table(data, patch, True)[1][row] if patch["hasReference"] else None
        return {"cell": cell, "trees": run["trees"], "engine": run["engine"], "run": run["id"],
                "context": dict(zip(data["columns"], rows[row])),
                "referenceContext": dict(zip(data["columns"], reference_row)) if reference_row is not None else None,
                "review": data["reviews"].get(f"{run['id']}:{row}:{column}")}

    def review(self, payload):
        with self.lock:
            detail = self.cell(payload["dataset"], payload["patch"], int(payload["row"]), payload["column"])
            if detail["run"] != payload.get("run"):
                raise ValueError("The run changed. Reload this cell before recording a review.")
            if payload.get("decision") not in {"confirmed", "dismissed", "pending"}:
                raise ValueError("Unknown review decision.")
            data = self.load(payload["dataset"])
            key = f"{detail['run']}:{int(payload['row'])}:{payload['column']}"
            data["reviews"][key] = {"decision": payload["decision"], "note": str(payload.get("note", ""))[:1000], "at": now()}
            self.save(data)
            return data["reviews"][key]

    def export(self, dataset_id):
        data = self.load(dataset_id)
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["dataset_id", "patch_id", "batch", "row_1based", "column", "value", "prediction", "ground_truth", "analyst_decision", "analyst_note", "run_id", "engine", "input_sha256", "artifact_sha256"])
        for patch in data["patches"]:
            run = self.run(data, patch)
            if patch["merged"] and run:
                for c in run["cells"]:
                    review = data["reviews"].get(f"{run['id']}:{c['row']}:{c['column']}", {})
                    writer.writerow([data["id"], patch["id"], patch["name"], c["row"] + 1, c["column"], c["value"], c["prediction"],
                                     c["truth"] if c["truth"] is not None else "", review.get("decision", "pending"), review.get("note", ""), run["id"], run["engine"], run["inputHash"], run.get("artifactSource", {}).get("sha256", "")])
        return output.getvalue()
