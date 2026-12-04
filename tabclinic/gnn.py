"""Two-layer edge-aware GraphSAGE on the row/column bipartite graph.

PyTorch is optional and imported only for hybrid trees. Checkpoints use JSON
numeric arrays rather than executable pickles; value features use stable hashes.
"""
import hashlib
import numpy as np


def _torch():
    try:
        import torch
        return torch
    except ImportError:
        raise ValueError("Install requirements-hybrid.txt to use GNN nodes.") from None


def _model():
    torch = _torch()
    nn = torch.nn
    class Layer(nn.Module):
        def __init__(self, in_dim, edge_dim, out_dim):
            super().__init__()
            self.message = nn.Linear(in_dim + edge_dim, out_dim)
            self.update = nn.Linear(in_dim + out_dim, out_dim)

        def forward(self, x, edges, attributes):
            src, dst = edges
            message = torch.relu(self.message(torch.cat([x[src], attributes], dim=1)))
            total = torch.zeros((len(x), message.shape[1]))
            total.index_add_(0, dst, message)
            degree = torch.bincount(dst, minlength=len(x)).clamp(min=1)[:, None]
            return torch.relu(self.update(torch.cat([x, total / degree], dim=1)))

    class Network(nn.Module):
        def __init__(self):
            super().__init__()
            self.conv1 = Layer(32, 32, 32)
            self.conv2 = Layer(32, 32, 32)
            self.output = nn.Linear(64, 1)

        def forward(self, x, edges, attributes, pairs):
            h = self.conv2(self.conv1(x, edges, attributes), edges, attributes)
            return self.output(torch.cat([h[pairs[0]], h[pairs[1]]], dim=1)).squeeze(1)
    return Network()


def _embedding(value):
    digest = hashlib.sha256(str(value).encode()).digest()
    return (np.frombuffer(digest, dtype=np.uint8).astype(np.float32) / 127.5) - 1


def _graph(columns, rows):
    torch = _torch()
    nr, nc = len(rows), len(columns)
    attributes = np.array([_embedding(v) for row in rows for v in row])
    cube = attributes.reshape(nr, nc, 32)
    features = np.concatenate([cube.mean(axis=1), cube.mean(axis=0)])
    source = np.repeat(np.arange(nr), nc)
    target = nr + np.tile(np.arange(nc), nr)
    pairs = torch.tensor(np.array([source, target]), dtype=torch.long)
    edges = torch.cat([pairs, pairs.flip(0)], dim=1)
    attr = torch.tensor(np.concatenate([attributes, attributes]), dtype=torch.float32)
    return torch.tensor(features), edges, attr, pairs


def train(columns, rows, labels, seed):
    if not labels:
        raise ValueError("A GNN node needs sample-path branch labels.")
    torch = _torch()
    torch.manual_seed(seed)
    torch.set_num_threads(min(2, torch.get_num_threads()))
    model = _model()
    graph = _graph(columns, rows)
    indices = torch.tensor([r * len(columns) + columns.index(c) for r, c, _ in labels])
    target = torch.tensor([float(b) for _, _, b in labels])
    optimizer = torch.optim.Adam(model.parameters(), lr=.01)
    for _ in range(40):
        optimizer.zero_grad()
        loss = torch.nn.functional.binary_cross_entropy_with_logits(model(*graph)[indices], target)
        loss.backward()
        optimizer.step()
    return {"architecture": "edge-sage-v1", "columns": columns,
            "state": {k: v.detach().tolist() for k, v in model.state_dict().items()}}


def predict(checkpoint, columns, rows):
    if checkpoint.get("architecture") != "edge-sage-v1" or checkpoint.get("columns") != columns:
        raise ValueError("GNN checkpoint schema does not match this source.")
    torch = _torch()
    model = _model()
    model.load_state_dict({k: torch.tensor(v) for k, v in checkpoint["state"].items()})
    model.eval()
    with torch.no_grad():
        return torch.sigmoid(model(*_graph(columns, rows))).numpy()
