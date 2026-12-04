"""Binary Dawid–Skene EM within one ensemble; never mixes ensemble identities."""
import numpy as np


def aggregate(votes, iterations=100, tolerance=1e-6):
    votes = np.asarray(votes)
    if votes.ndim != 2 or not votes.shape[0] or not votes.shape[1] or not np.isin(votes, [0, 1]).all():
        raise ValueError("Expected a nonempty cell-by-tree binary vote matrix.")
    n, workers = votes.shape
    if workers == 1:
        p = votes[:, 0].astype(float)
        return {"prediction": p.astype(int), "probability": p,
                "reliability": np.ones(workers), "iterations": 0}
    p = (votes.sum(axis=1) + .5) / (workers + 1)
    posterior = np.column_stack([1-p, p])
    confusion = np.zeros((workers, 2, 2))
    for iteration in range(iterations):
        prior = (posterior.sum(axis=0) + 1) / (n + 2)
        for w in range(workers):
            for true in range(2):
                # Weak diagonal regularization fixes label orientation; no truth labels.
                counts = np.array([posterior[votes[:, w] == out, true].sum() for out in range(2)])
                counts += np.array([1.1 if out == true else .1 for out in range(2)])
                confusion[w, true] = counts / counts.sum()
        logp = np.tile(np.log(prior), (n, 1))
        for w in range(workers):
            logp += np.log(np.clip(confusion[w][:, votes[:, w]].T, 1e-12, 1))
        updated = np.exp(logp - logp.max(axis=1, keepdims=True))
        updated /= updated.sum(axis=1, keepdims=True)
        delta = np.max(np.abs(updated - posterior))
        posterior = updated
        if delta < tolerance:
            break
    p = posterior[:, 1]
    # Preserve unanimous outcomes in the degenerate all-one-class case.
    p[votes.sum(axis=1) == 0] = 0
    p[votes.sum(axis=1) == workers] = 1
    return {"prediction": (p > .5).astype(int), "probability": p,
            "reliability": (confusion[:, 0, 0] + confusion[:, 1, 1]) / 2,
            "iterations": iteration + 1}
