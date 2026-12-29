"""mHC retrofit: Manifold-Constrained Hyper-Connections on a pretrained model.

The paper (arXiv 2512.24880, DeepSeek) widens the residual stream into n
streams. Per token, three learned maps read, write and mix them:

    H_pre  = sigmoid(a_pre  * (x' @ phi_pre)  + b_pre)          1 x n
    H_post = 2 sigmoid(a_post * (x' @ phi_post) + b_post)        1 x n
    H_res  = Sinkhorn(a_res * mat(x' @ phi_res) + b_res)         n x n, doubly stochastic
    x_{l+1} = H_res x_l + H_post^T F(H_pre x_l)

where x' = RMSNorm(vec(x_l)). Doubly stochastic mixing keeps the signal bounded at
any depth (the paper's gain bound ~1.6 against ~3000 for unconstrained HC).

The paper only pretrains with mHC. This module is Ash's *retrofit experiment*
(approved as untested): it wraps each decoder layer of an existing model and
initialises it so the wrapped model computes what the base model computes (n
identical streams, H_pre = 1/n, H_post = 1, any doubly stochastic H_res, the mean
at the end; a 1e-3 random phi breaks the streams' symmetry, a ~1e-6 difference);
fine-tuning then learns to use the streams.

Two choices differ from the paper, on purpose: F is the whole decoder layer's
residual branch (layer(h) - h) rather than attention and MLP separately (so any
Hugging Face decoder works without re-implementing its attention), and the
streams are collapsed by their mean before the final norm.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

import torch
import torch.nn as nn
import torch.nn.functional as F

SINKHORN_ITERS = 20          # the paper's t_max
ALPHA_INIT = 0.01            # the paper's gating init
# H_res starts near the identity but not at it: a saturated Sinkhorn (logits of +-12)
# has a gradient of ~exp(-24) and the mixing could never learn, and the mixing is what
# carries most of mHC's gain (the paper's Table 1). Identical streams stay identical
# under ANY doubly stochastic H_res, so a soft start costs no function preservation.
RES_DIAG_LOGIT = 2.0
# A tiny random phi breaks the symmetry between the n identical streams; with phi = 0
# every stream would get the same gradient forever (exactness at init: ~1e-6).
PHI_INIT_STD = 1e-3


def sinkhorn(logits: torch.Tensor, iters: int = SINKHORN_ITERS) -> torch.Tensor:
    """exp(logits) projected onto doubly stochastic matrices (rows and columns sum to 1),
    by alternating row and column normalization, in log space for stability."""
    log_m = logits
    for _ in range(iters):
        log_m = log_m - torch.logsumexp(log_m, dim=-1, keepdim=True)
        log_m = log_m - torch.logsumexp(log_m, dim=-2, keepdim=True)
    return log_m.exp()


class MHCCoefficients(nn.Module):
    """The per-token H_pre, H_post, H_res of one wrapped layer (computed in float32)."""

    def __init__(self, n: int, width: int, eps: float = 1e-6):
        super().__init__()
        self.n, self.width, self.eps = n, width, eps
        self.phi = nn.Parameter(torch.randn(n * width, n * n + 2 * n) * PHI_INIT_STD)
        self.alpha = nn.Parameter(torch.full((3,), ALPHA_INIT))
        self.b_pre = nn.Parameter(torch.full((n,), math.log(1.0 / (n - 1)) if n > 1 else 10.0))
        self.b_post = nn.Parameter(torch.zeros(n))
        self.b_res = nn.Parameter(RES_DIAG_LOGIT * torch.eye(n))

    def forward(self, streams: torch.Tensor):
        n = self.n
        x = streams.reshape(*streams.shape[:-2], n * self.width).float()
        x = x * torch.rsqrt(x.pow(2).mean(-1, keepdim=True) + self.eps)
        proj = x @ self.phi
        pre = torch.sigmoid(self.alpha[0] * proj[..., :n] + self.b_pre)
        post = 2.0 * torch.sigmoid(self.alpha[1] * proj[..., n:2 * n] + self.b_post)
        res_logits = self.alpha[2] * proj[..., 2 * n:].reshape(*proj.shape[:-1], n, n) + self.b_res
        return pre, post, sinkhorn(res_logits)


def decoder_layers(model: nn.Module) -> nn.ModuleList:
    for path in ("model.layers", "model.model.layers", "transformer.h", "layers"):
        obj: Any = model
        try:
            for part in path.split("."):
                obj = getattr(obj, part)
        except AttributeError:
            continue
        if isinstance(obj, nn.ModuleList) and len(obj) > 0:
            return obj
    raise ValueError("cannot find the decoder layers of this model")


def hidden_width(model: nn.Module) -> int:
    config = getattr(model, "config", None)
    for key in ("hidden_size", "n_embd", "d_model"):
        if config is not None and getattr(config, key, None):
            return int(getattr(config, key))
    raise ValueError("cannot read the model's hidden size")


def retrofit_mhc(model: nn.Module, n: int = 4) -> nn.Module:
    """Wrap every decoder layer of `model` in place. Returns the model."""
    layers = decoder_layers(model)
    width = hidden_width(model)
    last = len(layers) - 1
    for index, layer in enumerate(layers):
        if hasattr(layer, "mhc"):
            continue
        param = next(layer.parameters())
        layer.mhc = MHCCoefficients(n, width).to(param.device)
        original = layer.forward

        def forward(hidden_states, *args, _layer=layer, _orig=original, _index=index, **kwargs):
            dtype = hidden_states.dtype
            b, t = hidden_states.shape[:2]
            if _index == 0 and hidden_states.shape[-1] == width:
                streams = hidden_states.unsqueeze(2).expand(b, t, n, width)
            else:
                streams = hidden_states.reshape(b, t, n, width)
            pre, post, res = _layer.mhc(streams)
            x_in = (pre.unsqueeze(-1) * streams.float()).sum(2).to(dtype)
            out = _orig(x_in, *args, **kwargs)
            h = out[0] if isinstance(out, tuple) else out
            branch = (h - x_in).float()
            new = torch.einsum("btij,btjc->btic", res, streams.float()) + post.unsqueeze(-1) * branch.unsqueeze(2)
            result = (new.mean(2) if _index == last else new.reshape(b, t, n * width)).to(dtype)
            return (result,) + tuple(out[1:]) if isinstance(out, tuple) else result

        layer.forward = forward
    model.config.ash_mhc_streams = n
    return model


def mhc_parameters(model: nn.Module) -> List[nn.Parameter]:
    return [p for name, p in model.named_parameters() if ".mhc." in f".{name}"]


def mhc_state_dict(model: nn.Module) -> Dict[str, torch.Tensor]:
    return {k: v.detach().cpu() for k, v in model.state_dict().items() if ".mhc." in f".{k}"}


def save_mhc(model: nn.Module, path: str) -> None:
    torch.save({"n": getattr(model.config, "ash_mhc_streams", 4), "state": mhc_state_dict(model)}, path)


def load_mhc(model: nn.Module, path: str) -> nn.Module:
    data = torch.load(path, map_location="cpu")
    retrofit_mhc(model, int(data["n"]))
    missing = model.load_state_dict(data["state"], strict=False)
    unexpected = [k for k in missing.unexpected_keys if ".mhc." in f".{k}"]
    if unexpected:
        raise ValueError(f"unexpected mHC keys: {unexpected[:3]}")
    return model


def mixing_report(model: nn.Module) -> Dict[str, float]:
    """How far training moved the mixing from where it started (diagonal logit
    RES_DIAG_LOGIT, alpha ALPHA_INIT): a retrofit that learned nothing reports ~0."""
    deltas, alphas = [], []
    for layer in decoder_layers(model):
        coeff = getattr(layer, "mhc", None)
        if coeff is None:
            continue
        start = sinkhorn(RES_DIAG_LOGIT * torch.eye(coeff.n, device=coeff.b_res.device))
        deltas.append(float((sinkhorn(coeff.b_res.detach().float()) - start).abs().max()))
        alphas.append(float(coeff.alpha.detach().abs().max()))
    return {"layers": len(deltas), "res_moved": max(deltas, default=0.0),
            "max_alpha": max(alphas, default=0.0)}
