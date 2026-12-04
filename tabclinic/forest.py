"""Tree induction, executable paths and incremental ensemble assessment."""
import math
import re
import numpy as np
from .consensus import aggregate
from .llm import generate
from .prompts import build_prompt
from .rules import compile_rule
from .typo import build_typo_profile


def validate_tree(payload, columns, rows, mode):
    nodes = payload.get("nodes")
    if not isinstance(nodes, list) or not 3 <= len(nodes) <= 63:
        raise ValueError("A generated tree needs 3–63 nodes.")
    lookup, functions, parents = {}, {}, {}
    for node in nodes:
        if not isinstance(node, dict) or not re.fullmatch(r"[A-Za-z0-9_-]{1,60}", str(node.get("node_id", ""))):
            raise ValueError("Invalid generated node ID.")
        nid, kind = node["node_id"], node.get("kind")
        if nid in lookup or kind not in ({"rule", "gnn", "leaf"} if mode == "hybrid" else {"rule", "leaf"}):
            raise ValueError("Invalid or duplicate generated node.")
        node = {k: node[k] for k in ["node_id", "kind", "name", "code", "params", "true_child", "false_child", "leaf_value"] if k in node}
        if len(str(node.get("name", ""))) > 120:
            raise ValueError("Generated node names must be short.")
        lookup[nid] = node
        if kind == "leaf":
            if type(node.get("leaf_value")) is not bool or node.get("true_child") or node.get("false_child"):
                raise ValueError("Leaf nodes must have a Boolean decision and no children.")
        elif kind == "rule":
            functions[nid] = compile_rule(node.get("code"))
    for nid, node in lookup.items():
        if node["kind"] == "leaf":
            continue
        children = [node.get("true_child"), node.get("false_child")]
        if children[0] == children[1] or any(c not in lookup for c in children):
            raise ValueError("Non-leaf nodes need two different valid children.")
        for child in children:
            parents[child] = parents.get(child, 0) + 1
    root = nodes[0]["node_id"]
    if root in parents or any(parents.get(nid) != 1 for nid in lookup if nid != root):
        raise ValueError("Generated nodes must form a rooted tree with unique parents.")
    visited = set()
    def visit(nid, depth=0):
        if nid in visited or depth > 16:
            raise ValueError("Generated tree is cyclic or exceeds depth 16.")
        visited.add(nid)
        if lookup[nid]["kind"] != "leaf":
            visit(lookup[nid]["true_child"], depth + 1)
            visit(lookup[nid]["false_child"], depth + 1)
    visit(root)
    if len(visited) != len(lookup):
        raise ValueError("Generated tree contains disconnected nodes.")
    labels = payload.get("sample_labels")
    if not isinstance(labels, list) or len(labels) != len(rows) * len(columns):
        raise ValueError("Generated labels must cover every sampled cell once.")
    seen, supervision = set(), {nid: [] for nid, n in lookup.items() if n["kind"] == "gnn"}
    for item in labels:
        r, col, path = item.get("row_id"), item.get("column"), item.get("path")
        if type(r) is not int or not 0 <= r < len(rows) or col not in columns or (r, col) in seen:
            raise ValueError("Invalid or duplicate sampled-cell label.")
        seen.add((r, col))
        if not isinstance(path, list) or not path or path[0] != root or len(set(path)) != len(path) or any(n not in lookup for n in path):
            raise ValueError("Invalid sampled-cell decision path.")
        row = dict(zip(columns, rows[r]))
        for a, b in zip(path, path[1:]):
            node = lookup[a]
            if node["kind"] == "leaf" or b not in {node["true_child"], node["false_child"]}:
                raise ValueError("Sample path does not follow the generated tree.")
            branch = b == node["true_child"]
            if node["kind"] == "rule" and bool(functions[a](row, col)) != branch:
                raise ValueError("A generated sample path disagrees with its executable rule.")
            if node["kind"] == "gnn":
                supervision[a].append((r, col, branch))
        leaf = lookup[path[-1]]
        if leaf["kind"] != "leaf" or type(item.get("is_error")) is not bool or leaf["leaf_value"] != item["is_error"]:
            raise ValueError("A sampled label disagrees with its terminal leaf.")
    return [lookup[n["node_id"]] for n in nodes], supervision


def induce(columns, rows, config, source_id):
    rng = np.random.default_rng(config["seed"])
    size = min(len(rows), max(config["treeCount"], math.ceil(len(rows) * config["samplePercent"] / 100)))
    indices = rng.choice(len(rows), size=size, replace=False)
    partitions = np.array_split(indices, min(config["treeCount"], size))
    result = []
    for i, indices in enumerate(partitions):
        sample = [rows[int(r)] for r in indices]
        dictionaries = [dict(zip(columns, row)) for row in sample]
        profile = build_typo_profile(dictionaries, columns)
        payload = generate(config, build_prompt(columns, dictionaries, config["nodeMode"], profile))
        nodes, supervision = validate_tree(payload, columns, sample, config["nodeMode"])
        models = {}
        if supervision:
            from .gnn import train
            for nid, labels in supervision.items():
                models[nid] = train(columns, rows, [(int(indices[r]), c, b) for r, c, b in labels], config["seed"] + i)
        result.append({"id": f"{source_id}-tree-{i+1}", "name": f"Tree {i+1} · {str(payload.get('name', 'Data checks'))[:70]}",
                       "nodes": nodes, "models": models, "source": source_id, "sampleRows": [int(r) for r in indices]})
    return result


def assess(trees, columns, rows, forest):
    records, matrix, display = [], [], []
    for tree in trees:
        nodes = {n["node_id"]: n for n in tree["nodes"]}
        functions = {nid: compile_rule(n["code"]) for nid, n in nodes.items() if n["kind"] == "rule"}
        scores = {}
        if tree.get("models"):
            from .gnn import predict
            scores = {nid: predict(weights, columns, rows) for nid, weights in tree["models"].items()}
        votes, traces = [], []
        for r, values in enumerate(rows):
            row = dict(zip(columns, values))
            for j, col in enumerate(columns):
                nid = tree["nodes"][0]["node_id"]
                path, evidence = [], []
                while True:
                    if nid in path or nid not in nodes:
                        raise ValueError("Invalid execution path.")
                    node = nodes[nid]
                    path.append(nid)
                    if node["kind"] == "leaf":
                        prediction = int(node["leaf_value"])
                        break
                    score = float(scores[nid][r * len(columns) + j]) if node["kind"] == "gnn" else None
                    branch = score > .5 if score is not None else bool(functions[nid](row, col))
                    evidence.append({"node_id": nid, "branch": branch, "score": score})
                    nid = node["true_child"] if branch else node["false_child"]
                votes.append(prediction)
                traces.append({"tree": tree["id"], "prediction": prediction, "path": path, "evidence": evidence})
        matrix.append(votes)
        records.append(traces)
        display.append({"id": tree["id"], "name": tree["name"], "nodes": tree["nodes"], "forest": forest})
    consensus = aggregate(np.array(matrix).T)
    for t, reliability in zip(display, consensus["reliability"]):
        t["reliability"] = float(reliability)
    return {"prediction": consensus["prediction"].tolist(), "probability": consensus["probability"].tolist(),
            "votes": records, "trees": display}


def evaluate(columns, rows, new_trees, existing_trees=(), reference=None):
    new = assess(new_trees, columns, rows, "added")
    old = assess(existing_trees, columns, rows, "existing") if existing_trees else None
    groups = [old, new] if old else [new]
    cells = []
    for i, value in enumerate(v for row in rows for v in row):
        r, c = divmod(i, len(columns))
        final = int(any(g["prediction"][i] for g in groups))
        cells.append({"row": r, "column": columns[c], "value": value, "prediction": final,
            "truth": int(value != reference[r][c]) if reference is not None else None,
            "reference": reference[r][c] if reference is not None else None,
            "confidence": None if old else new["probability"][i],
            "forestResults": [{"forest": name, "prediction": g["prediction"][i], "probability": g["probability"][i]}
                              for name, g in ([("existing", old), ("added", new)] if old else [("added", new)])],
            "votes": [votes[i] for group in groups for votes in group["votes"]]})
    incremental = None
    if old:
        from .workspace import metrics
        def summarize(prediction):
            sample = [{"prediction": p, "truth": cells[i]["truth"]} for i, p in enumerate(prediction)]
            return {"errors": sum(prediction), "metrics": metrics(sample)}
        incremental = {"oldOnly": sum(a and not b for a, b in zip(old["prediction"], new["prediction"])),
            "newOnly": sum(b and not a for a, b in zip(old["prediction"], new["prediction"])),
            "scores": {"old_only": summarize(old["prediction"]), "new_only": summarize(new["prediction"]),
                       "incremental_union": summarize([c["prediction"] for c in cells])}}
    return {"engine": "forested", "cells": cells, "trees": [t for g in groups for t in g["trees"]],
            "newTrees": new_trees, "incremental": incremental}
