#!/usr/bin/env python3
"""
TabClinic demo server for ForestED outputs.

This is intentionally dependency-light: it uses only the Python standard
library and reads the CSV/JSON artifacts already produced by ForestED.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import mimetypes
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
STATIC_DIR = ROOT / "tabclinic_static"
PATCH_REGISTRY = DATA_DIR / "tabclinic_patches.json"
UPLOAD_DIR = DATA_DIR / "tabclinic_uploads"
DEFAULT_LIMIT = 250
MISSING_VALUES = {"", "na", "n/a", "null", "none", "nan", "empty", "empty (wait to be cleaned)"}


def read_csv_rows(path: Path, limit: int | None = None) -> list[dict[str, str]]:
    if not path.exists():
        return []
    rows: list[dict[str, str]] = []
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append({k: (v if v is not None else "") for k, v in row.items()})
            if limit is not None and len(rows) >= limit:
                break
    return rows


def read_csv_header(path: Path) -> list[str]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        return next(reader, [])


def count_csv_rows(path: Path) -> int:
    if not path.exists():
        return 0
    with path.open("r", encoding="utf-8", newline="") as f:
        return max(0, sum(1 for _ in f) - 1)


def read_csv_row(path: Path, row_index: int) -> dict[str, str]:
    if not path.exists() or row_index < 0:
        return {}
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for idx, row in enumerate(reader):
            if idx == row_index:
                return {k: (v if v is not None else "") for k, v in row.items()}
    return {}


def read_patch_preview(dataset_id: str, limit: int = 12) -> dict:
    """Return representative dirty D2 rows, prioritizing rows that differ from clean D2."""
    dirty_path = DATA_DIR / f"{dataset_id}_error-01_d2.csv"
    clean_path = DATA_DIR / f"{dataset_id}_clean_d2.csv"
    if not dirty_path.exists():
        dataset = find_dataset(dataset_id)
        if dataset:
            dirty_path = dataset["dirty"]
            clean_path = dataset["clean"]
    if not dirty_path.exists():
        return {"title": "Patch Preview", "subtitle": "No cached patch file found", "headers": [], "rows": []}

    headers = read_csv_header(dirty_path)
    dirty_rows = read_csv_rows(dirty_path)
    clean_rows = read_csv_rows(clean_path) if clean_path.exists() else []
    changed_indices: list[int] = []
    for idx, dirty in enumerate(dirty_rows):
        clean = clean_rows[idx] if idx < len(clean_rows) else {}
        if clean and any(dirty.get(col, "") != clean.get(col, "") for col in headers):
            changed_indices.append(idx)

    if changed_indices:
        step = max(1, len(changed_indices) // limit)
        selected_indices = changed_indices[::step][:limit]
    else:
        step = max(1, len(dirty_rows) // limit)
        selected_indices = list(range(0, len(dirty_rows), step))[:limit]

    visible_headers = headers[:8]
    rows = []
    for idx in selected_indices:
        row = dirty_rows[idx]
        clean = clean_rows[idx] if idx < len(clean_rows) else {}
        changed_cols = [col for col in headers if clean and row.get(col, "") != clean.get(col, "")]
        rows.append({
            "patchRow": idx + 1,
            "globalRow": idx + 501 if dirty_path.name.endswith("_d2.csv") else idx + 1,
            "changedColumns": changed_cols,
            "values": [row.get(col, "") for col in visible_headers],
        })

    return {
        "title": "Real D2 Patch Preview",
        "subtitle": f"{dirty_path.name} · {len(dirty_rows)} rows · showing changed representative rows",
        "headers": ["PatchRow", "GlobalRow", *visible_headers, "ChangedCols"],
        "rows": [
            [str(r["patchRow"]), str(r["globalRow"]), *r["values"], ", ".join(r["changedColumns"])]
            for r in rows
        ],
    }


def load_json(path: Path, default=None):
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def as_float(value, default: float = 0.0) -> float:
    try:
        if value in (None, ""):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def as_int(value, default: int = 0) -> int:
    try:
        if value in (None, ""):
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def pct(value: float) -> float:
    return round(float(value) * 100.0, 2)


def is_missing(value: str) -> bool:
    return str(value).strip().lower() in MISSING_VALUES


def metric_counts(y_true: list[int], y_pred: list[int]) -> dict[str, float | int]:
    tp = sum(1 for t, p in zip(y_true, y_pred) if t == 1 and p == 1)
    fp = sum(1 for t, p in zip(y_true, y_pred) if t == 0 and p == 1)
    fn = sum(1 for t, p in zip(y_true, y_pred) if t == 1 and p == 0)
    tn = sum(1 for t, p in zip(y_true, y_pred) if t == 0 and p == 0)
    total = max(1, tp + fp + fn + tn)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0

    return {
        "accuracy": (tp + tn) / total,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
    }


def discover_datasets() -> list[dict]:
    datasets: list[dict] = []
    for dirty in sorted(DATA_DIR.glob("*_error-01.csv")):
        name = dirty.name.replace("_error-01.csv", "")
        clean = DATA_DIR / f"{name}_clean.csv"
        if not clean.exists():
            continue
        output_dirs = []
        for outdir in sorted(DATA_DIR.glob(f"{name}*")):
            if outdir.is_dir() and (outdir / "predictions.csv").exists():
                metrics = load_json(outdir / "metrics.json", {})
                output_dirs.append(
                    {
                        "name": outdir.name,
                        "path": str(outdir.relative_to(ROOT)),
                        "hasMetrics": (outdir / "metrics.json").exists(),
                        "f1": as_float((metrics.get("overall") or {}).get("f1")),
                        "partitions": len(list(outdir.glob("partition_*"))),
                    }
                )
        datasets.append(
            {
                "id": name,
                "label": name.title(),
                "dirty": str(dirty.relative_to(ROOT)),
                "clean": str(clean.relative_to(ROOT)),
                "rows": count_csv_rows(dirty),
                "columns": len(read_csv_header(dirty)),
                "outputs": output_dirs,
                "ready": bool(output_dirs),
            }
        )
    return datasets


def find_dataset(dataset_id: str) -> dict | None:
    return next((d for d in discover_datasets() if d["id"] == dataset_id), None)


def default_output_dir(dataset: dict) -> Path | None:
    if not dataset["outputs"]:
        return None
    return ROOT / dataset["outputs"][0]["path"]


def selected_output_dir(dataset: dict, output_name: str | None = None) -> Path | None:
    if not dataset["outputs"]:
        return None
    if output_name:
        for output in dataset["outputs"]:
            if output["name"] == output_name or output["path"] == output_name:
                return ROOT / output["path"]
    return default_output_dir(dataset)


def safe_relative_path(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    path = Path(value)
    if path.is_absolute():
        try:
            return str(path.resolve().relative_to(ROOT))
        except ValueError:
            return str(path)
    return str(path)


def read_patch_registry() -> list[dict]:
    data = load_json(PATCH_REGISTRY, [])
    return data if isinstance(data, list) else []


def write_patch_registry(patches: list[dict]) -> None:
    write_json(PATCH_REGISTRY, patches)


def register_patch(payload: dict) -> dict:
    dataset_id = str(payload.get("dataset", "")).strip()
    if not find_dataset(dataset_id):
        raise ValueError(f"Unknown dataset: {dataset_id}")
    patch = {
        "id": re.sub(r"[^a-zA-Z0-9_-]+", "_", str(payload.get("name", "")).strip()).strip("_"),
        "name": str(payload.get("name", "")).strip(),
        "dataset": dataset_id,
        "dirty": safe_relative_path(str(payload.get("dirty", "")).strip()),
        "clean": safe_relative_path(str(payload.get("clean", "")).strip()),
        "output": safe_relative_path(str(payload.get("output", "")).strip()),
        "notes": str(payload.get("notes", "")).strip(),
    }
    if not patch["id"]:
        patch["id"] = f"{dataset_id}_patch_{len(read_patch_registry()) + 1}"
        patch["name"] = patch["name"] or patch["id"]
    if not patch["dirty"]:
        raise ValueError("Patch dirty CSV path is required")

    patches = [p for p in read_patch_registry() if not (p.get("dataset") == dataset_id and p.get("id") == patch["id"])]
    patches.append(patch)
    write_patch_registry(patches)
    return enrich_patch(patch)


def upload_patch(payload: dict) -> dict:
    dataset_id = str(payload.get("dataset", "")).strip()
    if not find_dataset(dataset_id):
        raise ValueError(f"Unknown dataset: {dataset_id}")

    patch_name = str(payload.get("name", "")).strip()
    patch_id = re.sub(r"[^a-zA-Z0-9_-]+", "_", patch_name).strip("_")
    if not patch_id:
        patch_id = f"{dataset_id}_patch_{len(read_patch_registry()) + 1}"
        patch_name = patch_id

    dirty_content = payload.get("dirtyContent", "")
    if not dirty_content:
        raise ValueError("Dirty CSV file content is required")

    clean_content = payload.get("cleanContent", "")
    patch_dir = UPLOAD_DIR / dataset_id / patch_id
    patch_dir.mkdir(parents=True, exist_ok=True)

    dirty_name = sanitize_filename(str(payload.get("dirtyFilename") or "dirty.csv"))
    clean_name = sanitize_filename(str(payload.get("cleanFilename") or "clean.csv"))
    dirty_path = patch_dir / dirty_name
    clean_path = patch_dir / clean_name if clean_content else None

    dirty_path.write_text(normalize_uploaded_text(dirty_content), encoding="utf-8")
    if clean_path:
        clean_path.write_text(normalize_uploaded_text(clean_content), encoding="utf-8")

    output = safe_relative_path(str(payload.get("output", "")).strip())
    if not output:
        output = f"data/{patch_id}_tabclinic_run"

    return register_patch(
        {
            "dataset": dataset_id,
            "name": patch_name,
            "dirty": str(dirty_path.relative_to(ROOT)),
            "clean": str(clean_path.relative_to(ROOT)) if clean_path else "",
            "output": output,
            "notes": str(payload.get("notes", "")).strip(),
        }
    )


def sanitize_filename(value: str) -> str:
    name = Path(value).name
    name = re.sub(r"[^a-zA-Z0-9_.-]+", "_", name).strip("._")
    return name or "upload.csv"


def normalize_uploaded_text(value: str) -> str:
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    return value if value.endswith("\n") else value + "\n"


def enrich_patch(patch: dict) -> dict:
    dirty = path_from_registry(patch.get("dirty", ""))
    clean = path_from_registry(patch.get("clean", ""))
    output = path_from_registry(patch.get("output", ""))
    ready = bool(output and (output / "ensemble_voting_details.csv").exists())
    rows = count_csv_rows(dirty) if dirty else 0
    columns = len(read_csv_header(dirty)) if dirty else 0
    return {
        **patch,
        "rows": rows,
        "columns": columns,
        "dirtyExists": bool(dirty and dirty.exists()),
        "cleanExists": bool(clean and clean.exists()),
        "outputExists": bool(output and output.exists()),
        "ready": ready,
        "outputName": output.name if output else "",
    }


def path_from_registry(value: str) -> Path | None:
    if not value:
        return None
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


def list_patches(dataset_id: str) -> list[dict]:
    return [enrich_patch(p) for p in read_patch_registry() if p.get("dataset") == dataset_id]


def summarize_output(dataset_id: str, outdir: Path, max_rows: int | None = None) -> dict:
    dataset = find_dataset(dataset_id)
    if not dataset:
        raise FileNotFoundError(f"Unknown dataset: {dataset_id}")

    dirty_path = ROOT / dataset["dirty"]
    clean_path = ROOT / dataset["clean"]
    columns = read_csv_header(dirty_path)
    row_count = count_csv_rows(dirty_path)
    metrics = load_json(outdir / "metrics.json", {})
    details = read_csv_rows(outdir / "ensemble_voting_details.csv")
    reliability = read_csv_rows(outdir / "worker_reliability.csv")

    if not details:
        raise FileNotFoundError(f"No ensemble_voting_details.csv in {outdir}")

    # Filter by row limit if specified
    if max_rows is not None:
        details = [r for r in details if as_int(r.get("row_id")) < max_rows]
        row_count = min(row_count, max_rows)

    y_true = [as_int(r.get("ground_truth")) for r in details]
    y_pred = [as_int(r.get("ensemble_prediction")) for r in details]

    # When filtering by rows, recompute metrics from filtered data;
    # otherwise use cached metrics.json if available.
    if max_rows is not None:
        overall = metric_counts(y_true, y_pred)
        per_column = compute_per_column(details, columns)
    else:
        overall = metrics.get("overall") or metric_counts(y_true, y_pred)
        per_column = metrics.get("per_column") or compute_per_column(details, columns)

    predicted_errors = sum(y_pred)
    ground_truth_errors = sum(y_true)
    non_missing = sum(1 for r in details if not is_missing(r.get("dirty_value", "")))
    anomaly_non_missing = sum(
        1 for r in details if as_int(r.get("ensemble_prediction")) == 1 and not is_missing(r.get("dirty_value", ""))
    )
    missing_cells = sum(1 for r in details if is_missing(r.get("dirty_value", "")))
    confidence_values = [as_float(r.get("confidence")) for r in details if r.get("confidence") not in (None, "")]
    avg_conf = sum(confidence_values) / len(confidence_values) if confidence_values else 0.0

    column_summaries = []
    for col in columns:
        rows = [r for r in details if r.get("column") == col]
        pred_count = sum(as_int(r.get("ensemble_prediction")) for r in rows)
        gt_count = sum(as_int(r.get("ground_truth")) for r in rows)
        avg_col_conf = sum(as_float(r.get("confidence")) for r in rows) / max(1, len(rows))
        m = per_column.get(col, {})
        column_summaries.append(
            {
                "name": col,
                "predictedErrors": pred_count,
                "groundTruthErrors": gt_count,
                "errorRate": pred_count / max(1, len(rows)),
                "confidence": avg_col_conf,
                "precision": as_float(m.get("precision")),
                "recall": as_float(m.get("recall")),
                "f1": as_float(m.get("f1")),
            }
        )
    column_summaries.sort(key=lambda x: (x["predictedErrors"], x["f1"]), reverse=True)

    top_errors = [
        normalize_detail_row(r)
        for r in sorted(
            [r for r in details if as_int(r.get("ensemble_prediction")) == 1],
            key=lambda x: (as_float(x.get("confidence")), as_float(x.get("prob_error"))),
            reverse=True,
        )[:DEFAULT_LIMIT]
    ]
    disagreements = [
        normalize_detail_row(r)
        for r in sorted(
            [r for r in details if as_int(r.get("ensemble_prediction")) != as_int(r.get("ground_truth"))],
            key=lambda x: as_float(x.get("confidence")),
        )[:DEFAULT_LIMIT]
    ]

    partitions = []
    for p in sorted(outdir.glob("partition_*"), key=lambda x: natural_key(x.name)):
        pm = load_json(p / "metrics.json", {})
        partitions.append(
            {
                "id": p.name,
                "index": as_int(p.name.replace("partition_", "")),
                "metrics": pm.get("overall") or pm,
                "treeNodes": len(load_json(p / "tree_spec.json", [])),
                "sampleLabels": len(read_csv_rows(p / "sample_labels.csv")),
            }
        )

    dirty_rows = read_csv_rows(dirty_path)
    if max_rows is not None:
        dirty_rows = dirty_rows[:max_rows]

    return {
        "dataset": dataset,
        "output": str(outdir.relative_to(ROOT)),
        "columns": columns,
        "rows": row_count,
        "llm": {
            "label": "GPT-5 / cached execution",
            "mode": "demo" if "demo" in outdir.name or "test" in outdir.name else "cached",
        },
        "overall": overall,
        "quality": {
            "predictedErrors": predicted_errors,
            "groundTruthErrors": ground_truth_errors,
            "anomalyRatio": anomaly_non_missing / max(1, non_missing),
            "missingCells": missing_cells,
            "avgConfidence": avg_conf,
        },
        "columnSummaries": column_summaries,
        "columnProfiles": build_column_profiles(dirty_rows, details, columns),
        "topErrors": top_errors,
        "disagreements": disagreements,
        "reliability": [
            {"worker": r.get("worker_id", r.get("worker", "")), "reliability": as_float(r.get("reliability"))}
            for r in reliability
        ],
        "partitions": partitions,
        "patches": patch_summary(details, columns),
        "registeredPatches": list_patches(dataset_id),
        "patchAggregation": aggregate_registered_patches(dataset_id, outdir),
        "preview": read_csv_rows(dirty_path, limit=25),
        "cleanPreview": read_csv_rows(clean_path, limit=25),
    }


def compute_per_column(details: list[dict[str, str]], columns: list[str]) -> dict[str, dict]:
    result = {}
    for col in columns:
        rows = [r for r in details if r.get("column") == col]
        result[col] = metric_counts(
            [as_int(r.get("ground_truth")) for r in rows],
            [as_int(r.get("ensemble_prediction")) for r in rows],
        )
    return result


def build_column_profiles(rows: list[dict[str, str]], details: list[dict[str, str]], columns: list[str]) -> list[dict]:
    if not rows:
        return []

    error_rows_by_column: dict[str, set[int]] = {col: set() for col in columns}
    for detail in details:
        if as_int(detail.get("ensemble_prediction")) == 1:
            error_rows_by_column.setdefault(detail.get("column", ""), set()).add(as_int(detail.get("row_id")))

    profiles = []
    for col in columns:
        values = [row.get(col, "") for row in rows]
        non_empty = [v for v in values if not is_missing(v)]
        unique_values = set(non_empty)
        sample_size = max(1, len(non_empty))
        top_counts: dict[str, int] = {}
        for value in non_empty:
            top_counts[value] = top_counts.get(value, 0) + 1
        top_values = sorted(top_counts.items(), key=lambda item: item[1], reverse=True)[:3]

        related_scores = []
        current_rows = error_rows_by_column.get(col, set())
        for other in columns:
            if other == col:
                continue
            overlap = len(current_rows & error_rows_by_column.get(other, set()))
            if overlap:
                related_scores.append((other, overlap))
        related_scores.sort(key=lambda item: item[1], reverse=True)

        profiles.append(
            {
                "name": col,
                "type": infer_column_type(non_empty),
                "missingRatio": sum(1 for value in values if is_missing(value)) / max(1, len(values)),
                "uniqueness": len(unique_values) / sample_size,
                "topValues": [{"value": value, "count": count} for value, count in top_values],
                "relatedColumns": [name for name, _ in related_scores[:3]],
            }
        )
    return profiles


def infer_column_type(values: list[str]) -> str:
    if not values:
        return "unknown"
    numeric_hits = 0
    date_hits = 0
    for value in values[:100]:
        text = str(value).strip()
        if not text:
            continue
        if re.fullmatch(r"-?\d+(\.\d+)?", text):
            numeric_hits += 1
        if re.fullmatch(r"\d{1,4}[-/]\d{1,2}[-/]\d{1,4}", text):
            date_hits += 1
    if numeric_hits >= max(3, len(values[:100]) * 0.5):
        return "numeric"
    if date_hits >= max(2, len(values[:100]) * 0.3):
        return "date"
    if len(set(values[:100])) <= max(8, len(values[:100]) * 0.2):
        return "categorical"
    return "text"


def normalize_detail_row(row: dict[str, str]) -> dict:
    return {
        "row_id": as_int(row.get("row_id")),
        "column": row.get("column", ""),
        "dirty_value": row.get("dirty_value", ""),
        "clean_value": row.get("clean_value", ""),
        "ground_truth": as_int(row.get("ground_truth")),
        "ensemble_prediction": as_int(row.get("ensemble_prediction")),
        "prob_error": as_float(row.get("prob_error")),
        "prob_ok": as_float(row.get("prob_ok")),
        "confidence": as_float(row.get("confidence")),
    }


def patch_summary(details: list[dict[str, str]], columns: list[str]) -> list[dict]:
    max_row = max((as_int(r.get("row_id")) for r in details), default=-1)
    if max_row < 0:
        return []
    midpoint = (max_row + 1) // 2
    patches = [("D1 initial patch", 0, midpoint), ("D2 incoming patch", midpoint, max_row + 1)]
    result = []
    for name, start, end in patches:
        rows = [r for r in details if start <= as_int(r.get("row_id")) < end]
        if not rows:
            continue
        m = metric_counts(
            [as_int(r.get("ground_truth")) for r in rows],
            [as_int(r.get("ensemble_prediction")) for r in rows],
        )
        result.append(
            {
                "name": name,
                "range": [start, end - 1],
                "rows": end - start,
                "cells": len(rows),
                "predictedErrors": sum(as_int(r.get("ensemble_prediction")) for r in rows),
                "groundTruthErrors": sum(as_int(r.get("ground_truth")) for r in rows),
                "metrics": m,
                "columnsTouched": sum(
                    1
                    for col in columns
                    if any(as_int(r.get("ensemble_prediction")) for r in rows if r.get("column") == col)
                ),
            }
        )
    return result


def aggregate_registered_patches(dataset_id: str, base_outdir: Path) -> dict:
    stages = [{"name": "Base run", "outdir": base_outdir, "kind": "base"}]
    for patch in list_patches(dataset_id):
        if patch.get("ready"):
            stages.append({"name": patch["name"], "outdir": path_from_registry(patch.get("output", "")), "kind": "patch"})

    stage_details = []
    for stage in stages:
        outdir = stage["outdir"]
        rows = read_csv_rows(outdir / "ensemble_voting_details.csv") if outdir else []
        if not rows:
            continue
        stage_details.append(
            {
                "name": stage["name"],
                "kind": stage["kind"],
                "cells": len(rows),
                "predictedErrors": sum(as_int(r.get("ensemble_prediction")) for r in rows),
                "groundTruthErrors": sum(as_int(r.get("ground_truth")) for r in rows),
                "details": rows,
            }
        )

    if not stage_details:
        return {"stages": [], "combined": None}

    combined: dict[tuple[int, str], dict] = {}
    for stage in stage_details:
        for row in stage["details"]:
            key = (as_int(row.get("row_id")), row.get("column", ""))
            entry = combined.setdefault(
                key,
                {
                    "row_id": key[0],
                    "column": key[1],
                    "ground_truth": as_int(row.get("ground_truth")),
                    "stage_predictions": [],
                },
            )
            entry["stage_predictions"].append(as_int(row.get("ensemble_prediction")))

    y_true = []
    y_pred = []
    for entry in combined.values():
        pred = 1 if any(entry["stage_predictions"]) else 0
        y_true.append(entry["ground_truth"])
        y_pred.append(pred)

    return {
        "rule": "unanimous-clean aggregation: final error = 1 if any ready stage predicts error",
        "stages": [
            {k: v for k, v in stage.items() if k != "details"}
            for stage in stage_details
        ],
        "combined": {
            "cells": len(combined),
            "predictedErrors": sum(y_pred),
            "groundTruthErrors": sum(y_true),
            "metrics": metric_counts(y_true, y_pred),
        },
    }


def pipeline_commands(dataset_id: str, patch: dict | None = None) -> dict:
    dataset = find_dataset(dataset_id)
    if not dataset:
        raise ValueError(f"Unknown dataset: {dataset_id}")

    if patch:
        dirty = patch.get("dirty") or dataset["dirty"]
        clean = patch.get("clean") or dataset["clean"]
        stem = Path(dirty).stem
        catalog = f"data/{stem}_catalog.json"
        sample = f"data/{stem}_gp_sample.csv"
        outdir = patch.get("output") or f"data/{stem}_tabclinic_run"
    else:
        dirty = dataset["dirty"]
        clean = dataset["clean"]
        catalog = f"data/{dataset_id}_error-01_catalog.json"
        sample = f"data/{dataset_id}_error-01_gp_sample.csv"
        outdir = f"data/{dataset_id}_tabclinic_run"

    commands = [
        f"python3 data_catalog.py {shell_quote(dirty)} --out {shell_quote(catalog)}",
        f"python3 gp_sampling.py {shell_quote(dirty)} --out {shell_quote(sample)} --frac 0.05",
        " ".join(
            [
                "python3 decision_forest.py",
                f"--clean {shell_quote(clean)}",
                f"--dirty {shell_quote(dirty)}",
                f"--sample {shell_quote(sample)}",
                f"--catalog {shell_quote(catalog)}",
                f"--outdir {shell_quote(outdir)}",
                "--batch_size 10",
                "--max_workers 1",
            ]
        ),
    ]
    return {
        "dataset": dataset_id,
        "dirty": dirty,
        "clean": clean,
        "catalog": catalog,
        "sample": sample,
        "outdir": outdir,
        "commands": commands,
    }


def shell_quote(value: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_./:@%+=,-]+", value):
        return value
    return "'" + value.replace("'", "'\"'\"'") + "'"


def natural_key(value: str):
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", value)]


def load_tree(outdir: Path, partition: str) -> dict:
    safe_partition = f"partition_{as_int(partition)}"
    pdir = outdir / safe_partition
    nodes = load_json(pdir / "tree_spec.json", [])
    labels = read_csv_rows(pdir / "sample_labels.csv", limit=150)
    report_sample = read_csv_rows(pdir / "full_table_report.csv", limit=100)
    return {
        "partition": safe_partition,
        "nodes": nodes,
        "sampleLabels": labels,
        "reportSample": report_sample,
    }


def load_cell(dataset_id: str, outdir: Path, row_id: int, column: str) -> dict:
    dataset = find_dataset(dataset_id)
    if not dataset:
        raise FileNotFoundError(f"Unknown dataset: {dataset_id}")

    details = read_csv_rows(outdir / "ensemble_voting_details.csv")
    detail = next((normalize_detail_row(r) for r in details if as_int(r.get("row_id")) == row_id and r.get("column") == column), None)
    reliability_rows = read_csv_rows(outdir / "worker_reliability.csv")
    reliability_by_partition = {
        f"partition_{idx}": as_float(row.get("reliability"))
        for idx, row in enumerate(reliability_rows)
    }
    partition_paths = []
    for p in sorted(outdir.glob("partition_*"), key=lambda x: natural_key(x.name)):
        nodes = load_json(p / "tree_spec.json", [])
        node_map = {node.get("node_id"): node for node in nodes}
        for r in read_csv_rows(p / "full_table_report.csv"):
            if as_int(r.get("row_id")) == row_id and r.get("column") == column:
                path_nodes = [part.strip() for part in str(r.get("path", "")).split("->") if part.strip()]
                partition_paths.append(
                    {
                        "partition": p.name,
                        "prediction": as_int(r.get("prediction")),
                        "ground_truth": as_int(r.get("ground_truth")),
                        "path": r.get("path", ""),
                        "path_length": as_int(r.get("path_length")),
                        "reliability": reliability_by_partition.get(p.name, 0.0),
                        "pathNodes": [
                            {
                                "node_id": node_id,
                                "kind": (node_map.get(node_id) or {}).get("kind", "leaf" if "leaf" in node_id else "rule"),
                                "name": (node_map.get(node_id) or {}).get("name", node_id),
                                "code": (node_map.get(node_id) or {}).get("code"),
                            }
                            for node_id in path_nodes
                        ],
                    }
                )
                break
    dirty_row = read_csv_row(ROOT / dataset["dirty"], row_id)
    clean_row = read_csv_row(ROOT / dataset["clean"], row_id)
    recommendation = ""
    if detail and detail.get("clean_value") and detail.get("clean_value") != detail.get("dirty_value"):
        recommendation = str(detail.get("clean_value"))

    return {
        "detail": detail,
        "partitionPaths": partition_paths,
        "rowContext": {
            "dirtyRow": dirty_row,
            "cleanRow": clean_row,
        },
        "explanation": {
            "summary": build_cell_summary(detail, partition_paths),
            "recommendedCorrection": recommendation,
        },
    }


def build_cell_summary(detail: dict | None, partition_paths: list[dict]) -> str:
    if not detail:
        return "No cell detail available."
    error_votes = sum(1 for path in partition_paths if as_int(path.get("prediction")) == 1)
    total_votes = max(1, len(partition_paths))
    strongest = max(partition_paths, key=lambda item: (as_float(item.get("reliability")), as_int(item.get("prediction"))), default=None)
    if strongest:
        lead = strongest.get("pathNodes", [])
        lead_node = next((node for node in lead if node.get("kind") in {"rule", "gnn"}), None)
        evidence = lead_node.get("name") if lead_node else strongest.get("partition")
        return (
            f"This cell is predicted as {'Error' if as_int(detail.get('ensemble_prediction')) == 1 else 'Clean'} "
            f"because {error_votes} out of {total_votes} trees vote Error. "
            f"The highest-weighted path is {evidence}."
        )
    return (
        f"This cell is predicted as {'Error' if as_int(detail.get('ensemble_prediction')) == 1 else 'Clean'} "
        f"with confidence {pct(as_float(detail.get('confidence')))/100:.2f}."
    )


class TabClinicHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        try:
            if path == "/":
                self.serve_file(STATIC_DIR / "index.html")
            elif path.startswith("/static/"):
                self.serve_file(STATIC_DIR / path.replace("/static/", "", 1))
            elif path == "/figures/framework.png":
                self.serve_file(ROOT / "figures" / "framework.png")
            elif path == "/api/datasets":
                self.send_json({"datasets": discover_datasets()})
            elif path == "/api/assessment":
                dataset_id = query.get("dataset", ["hospital"])[0]
                output_name = query.get("output", [None])[0]
                max_rows_str = query.get("rows", [None])[0]
                max_rows = as_int(max_rows_str) if max_rows_str else None
                dataset = find_dataset(dataset_id)
                if not dataset:
                    self.send_error_json(404, f"Unknown dataset: {dataset_id}")
                    return
                outdir = selected_output_dir(dataset, output_name)
                if not outdir:
                    self.send_error_json(404, f"No cached ForestED output found for {dataset_id}")
                    return
                self.send_json(summarize_output(dataset_id, outdir, max_rows))
            elif path == "/api/tree":
                dataset_id = query.get("dataset", ["hospital"])[0]
                partition = query.get("partition", ["0"])[0]
                output_name = query.get("output", [None])[0]
                dataset = find_dataset(dataset_id)
                outdir = selected_output_dir(dataset, output_name) if dataset else None
                if not outdir:
                    self.send_error_json(404, "No output directory found")
                    return
                self.send_json(load_tree(outdir, partition))
            elif path == "/api/cell":
                dataset_id = query.get("dataset", ["hospital"])[0]
                output_name = query.get("output", [None])[0]
                row_id = as_int(query.get("row_id", ["0"])[0])
                column = query.get("column", [""])[0]
                dataset = find_dataset(dataset_id)
                outdir = selected_output_dir(dataset, output_name) if dataset else None
                if not outdir:
                    self.send_error_json(404, "No output directory found")
                    return
                self.send_json(load_cell(dataset_id, outdir, row_id, column))
            elif path == "/api/patches":
                dataset_id = query.get("dataset", ["hospital"])[0]
                self.send_json({"patches": list_patches(dataset_id)})
            elif path == "/api/patch_preview":
                dataset_id = query.get("dataset", ["hospital"])[0]
                limit = as_int(query.get("limit", ["12"])[0], 12)
                self.send_json(read_patch_preview(dataset_id, limit))
            elif path == "/api/pipeline_command":
                dataset_id = query.get("dataset", ["hospital"])[0]
                patch_id = query.get("patch", [""])[0]
                patch = next((p for p in list_patches(dataset_id) if p.get("id") == patch_id), None) if patch_id else None
                self.send_json(pipeline_commands(dataset_id, patch))
            else:
                self.send_error_json(404, "Not found")
        except Exception as exc:  # Keep the demo debuggable from the browser.
            self.send_error_json(500, str(exc))

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/patches/register":
                payload = self.read_json_body()
                self.send_json({"patch": register_patch(payload)}, status=201)
            elif path == "/api/patches/upload":
                payload = self.read_json_body()
                self.send_json({"patch": upload_patch(payload)}, status=201)
            elif path == "/api/pipeline/analyze":
                self.handle_pipeline_analyze()
            elif path == "/api/pipeline/merge":
                self.handle_pipeline_merge()
            else:
                self.send_error_json(404, "Not found")
        except Exception as exc:
            self.send_error_json(500, str(exc))

    def handle_pipeline_analyze(self):
        """Simulated analysis — returns cached ForestED metrics for D2 (rows 500-999)."""
        payload = self.read_json_body()
        dataset_id = str(payload.get("dataset", "hospital"))
        llm_model = str(payload.get("llmModel", "GPT-5"))
        dataset = find_dataset(dataset_id)
        if not dataset:
            self.send_error_json(404, f"Unknown dataset: {dataset_id}")
            return
        outdir = default_output_dir(dataset)
        if not outdir:
            self.send_error_json(404, "No cached ForestED output found")
            return

        # Simulate D2 (rows 500-999) analysis by fetching full data and filtering
        full = summarize_output(dataset_id, outdir)
        # Get D2-only metrics: filter details where row_id >= 500
        all_details = read_csv_rows(outdir / "ensemble_voting_details.csv")
        d2_details = [r for r in all_details if as_int(r.get("row_id")) >= 500]
        d2_true = [as_int(r.get("ground_truth")) for r in d2_details]
        d2_pred = [as_int(r.get("ensemble_prediction")) for r in d2_details]
        d2_metrics = metric_counts(d2_true, d2_pred)
        d2_errors = sum(1 for r in d2_details if as_int(r.get("ensemble_prediction")) == 1)
        d2_gt = sum(1 for r in d2_details if as_int(r.get("ground_truth")) == 1)

        self.send_json({
            "status": "completed",
            "llmModel": llm_model,
            "rowsAnalyzed": len(d2_details) // len(full["columns"]) if full["columns"] else 0,
            "cellsAnalyzed": len(d2_details),
            "metrics": {
                "overall": d2_metrics,
                "predictedErrors": d2_errors,
                "groundTruthErrors": d2_gt,
            },
            "topErrors": [
                normalize_detail_row(r) for r in sorted(
                    [r for r in d2_details if as_int(r.get("ensemble_prediction")) == 1],
                    key=lambda x: as_float(x.get("confidence")),
                    reverse=True,
                )[:10]
            ],
        })

    def handle_pipeline_merge(self):
        """Return combined metrics for all rows (D1 + D2 merged)."""
        payload = self.read_json_body()
        dataset_id = str(payload.get("dataset", "hospital"))
        dataset = find_dataset(dataset_id)
        if not dataset:
            self.send_error_json(404, f"Unknown dataset: {dataset_id}")
            return
        outdir = default_output_dir(dataset)
        if not outdir:
            self.send_error_json(404, "No cached ForestED output found")
            return

        # Return full dataset assessment
        full = summarize_output(dataset_id, outdir)
        self.send_json({
            "status": "merged",
            "rows": full["rows"],
            "overall": full["overall"],
            "quality": full["quality"],
            "columnSummaries": full["columnSummaries"],
            "topErrors": full["topErrors"],
            "message": "D2 patch merged into overview. Metrics now reflect all rows.",
        })

    def read_json_body(self) -> dict:
        length = as_int(self.headers.get("Content-Length"))
        raw = self.rfile.read(length).decode("utf-8") if length else "{}"
        payload = json.loads(raw or "{}")
        if not isinstance(payload, dict):
            raise ValueError("Expected JSON object")
        return payload

    def log_message(self, fmt, *args):
        print(f"[TabClinic] {self.address_string()} - {fmt % args}")

    def serve_file(self, path: Path):
        if not path.exists() or not path.is_file():
            self.send_error_json(404, f"File not found: {path.name}")
            return
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, payload, status: int = 200):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_error_json(self, status: int, message: str):
        self.send_json({"error": message}, status=status)


def main():
    parser = argparse.ArgumentParser(description="Run the TabClinic ForestED demo platform.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), TabClinicHandler)
    print(f"TabClinic demo running at http://{args.host}:{args.port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping TabClinic demo.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
