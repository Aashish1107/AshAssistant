"""The decision head: agent decisions in an embedding space (VL-JEPA, arXiv 2512.10942).

VL-JEPA predicts the embedding of an answer and picks the nearest candidate
instead of decoding it. Ash does the same for its control decisions: "which tool
next?", "is the task done?". A linear map takes Ash-Core's pooled final hidden
state (colibri with Ash's engine patch: x_colibri_hidden) into the space of a small
text embedder (Ash-Sense), where each possible decision is the embedding of its
description. Training is VL-JEPA's bidirectional InfoNCE; the paper found it
beats cosine/L1/L2 regression losses and needs the contrastive term against
collapse. A decision then costs one prompt read and a dot product, no decoding.

Training uses PyTorch; `DecisionHead.load_json` + `predict` run in pure Python, so
AshCode can use a trained head without PyTorch.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ANSWER_TEXT = "Reply to the user with the final answer: the task is done, no more tools are needed."


def label_texts(tool_schemas: Sequence[Dict[str, Any]]) -> Dict[str, str]:
    """What each decision means, in words, for the embedder."""
    texts = {"answer": ANSWER_TEXT}
    for tool in tool_schemas:
        fn = tool.get("function", tool)
        texts[fn["name"]] = f"Call the tool {fn['name']}: {fn.get('description', '')}"
    return texts


def train_head(features, labels: List[str], label_embeddings: Dict[str, List[float]], epochs: int = 200,
               lr: float = 1e-2, reverse_weight: float = 0.5, seed: int = 0, log: Any = print) -> Dict[str, Any]:
    """features: [N, D_h] hidden states; labels: N label names; label_embeddings: name -> [D_y].
    Returns the head as a JSON-able dict."""
    import torch
    import torch.nn.functional as F

    torch.manual_seed(seed)
    names = sorted(label_embeddings)
    index = {n: i for i, n in enumerate(names)}
    x = torch.as_tensor(features, dtype=torch.float32)
    y = torch.as_tensor([index[l] for l in labels])
    targets = F.normalize(torch.as_tensor([label_embeddings[n] for n in names], dtype=torch.float32), dim=-1)
    mean = x.mean(0, keepdim=True)
    std = x.std(0, keepdim=True).clamp_min(1e-6)
    xn = (x - mean) / std
    w = torch.nn.Parameter(torch.randn(x.shape[1], targets.shape[1]) * (1.0 / math.sqrt(x.shape[1])))
    log_scale = torch.nn.Parameter(torch.tensor(math.log(1 / 0.07)))
    opt = torch.optim.AdamW([w, log_scale], lr=lr, weight_decay=1e-4)
    for epoch in range(epochs):
        pred = F.normalize(xn @ w, dim=-1)
        sims = pred @ targets.T * log_scale.exp().clamp(max=100)
        forward = F.cross_entropy(sims, y)
        # the other direction: each label picks out the states that carry it
        present = torch.unique(y)
        rev = sims[:, present].T                          # [labels in batch, N]
        positive = (y.unsqueeze(0) == present.unsqueeze(1)).float()
        reverse = -(torch.log_softmax(rev, dim=-1) * positive).sum(-1) / positive.sum(-1)
        loss = forward + reverse_weight * reverse.mean()
        opt.zero_grad()
        loss.backward()
        opt.step()
        if log and (epoch % 50 == 0 or epoch == epochs - 1):
            acc = float((sims.argmax(-1) == y).float().mean())
            log(f"  head epoch {epoch + 1}/{epochs}: loss {loss.item():.4f}, train accuracy {acc:.3f}")
    return {"version": 1, "labels": names, "weight": w.detach().tolist(), "mean": mean[0].tolist(),
            "std": std[0].tolist(), "scale": float(log_scale.detach().exp()),
            "label_embeddings": targets.tolist()}


class DecisionHead:
    """A trained head, applied in pure Python."""

    def __init__(self, data: Dict[str, Any]):
        self.labels: List[str] = data["labels"]
        self.weight: List[List[float]] = data["weight"]
        self.mean: List[float] = data["mean"]
        self.std: List[float] = data["std"]
        self.scale: float = data["scale"]
        self.targets: List[List[float]] = data["label_embeddings"]

    @classmethod
    def load_json(cls, path: Path) -> "DecisionHead":
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def save_json(self, path: Path) -> None:
        Path(path).write_text(json.dumps({"version": 1, "labels": self.labels, "weight": self.weight,
                                          "mean": self.mean, "std": self.std, "scale": self.scale,
                                          "label_embeddings": self.targets}), encoding="utf-8")

    def predict(self, hidden: Sequence[float], allowed: Optional[Sequence[str]] = None) -> Tuple[str, Dict[str, float]]:
        x = [(h - m) / s for h, m, s in zip(hidden, self.mean, self.std)]
        cols = len(self.weight[0])
        z = [0.0] * cols
        for xi, row in zip(x, self.weight):
            if xi:
                for j in range(cols):
                    z[j] += xi * row[j]
        norm = math.sqrt(sum(v * v for v in z)) or 1.0
        z = [v / norm for v in z]
        logits = {}
        for name, t in zip(self.labels, self.targets):
            if allowed is None or name in allowed:
                logits[name] = self.scale * sum(a * b for a, b in zip(z, t))
        top = max(logits.values())
        exp = {k: math.exp(v - top) for k, v in logits.items()}
        total = sum(exp.values())
        probs = {k: v / total for k, v in exp.items()}
        return max(probs, key=probs.get), probs
