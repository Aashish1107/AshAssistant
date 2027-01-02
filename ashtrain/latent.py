"""Ash-Think: latent "thoughts" with a RecursiveLink (arXiv 2604.25917).

RecursiveMAS feeds an agent's last-layer hidden state back as its next input
embedding, m times, before any text is decoded: R_in(h) = h + W2 GELU(W1 h).
Only the link is trained; the model stays frozen. Its accuracy plateaued around
m = 80 latent steps.

The paper never tests one model recurring on itself, which is what a single-model
Ash needs; this is Ash's prototype of that, for small dense models first, with the
latents placed AFTER the context so the context's KV cache is reused (the paper's
templates put them before the question). Two training stages, as in the paper:

  inner  warm start: 1 - cos(mean of the m link outputs, mean of the answer's
         token embeddings). The paper does not say how m latents align with the
         answer's length; matching their means is our choice.
  outer  cross-entropy on the answer decoded after the m latent steps, back
         through the whole unrolled recursion, model frozen.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import torch
import torch.nn as nn
import torch.nn.functional as F


class RecursiveLink(nn.Module):
    """R_in(h) = h + W2 GELU(W1 h); W2 starts at zero, so the link starts as the identity."""

    def __init__(self, width: int, inner: Optional[int] = None):
        super().__init__()
        inner = inner or width
        self.w1 = nn.Linear(width, inner)
        self.w2 = nn.Linear(inner, width)
        nn.init.zeros_(self.w2.weight)
        nn.init.zeros_(self.w2.bias)

    def forward(self, h: torch.Tensor) -> torch.Tensor:
        return h + self.w2(F.gelu(self.w1(h)))


def _last_hidden(out: Any) -> torch.Tensor:
    return out.hidden_states[-1][:, -1:, :]


def latent_steps(model: nn.Module, link: RecursiveLink, context_ids: torch.Tensor, m: int,
                 track_grad: bool = False) -> Tuple[Any, List[torch.Tensor], torch.Tensor]:
    """Read the context, then run m latent steps. Returns (cache, the link outputs,
    the logits that predict the first answer token)."""
    with torch.no_grad():
        out = model(input_ids=context_ids, use_cache=True, output_hidden_states=True)
    past, h, logits = out.past_key_values, _last_hidden(out).detach(), out.logits[:, -1:].detach()
    dtype = next(model.parameters()).dtype
    latents: List[torch.Tensor] = []
    ctx = torch.enable_grad() if track_grad else torch.no_grad()
    with ctx:
        for _ in range(m):
            e = link(h.float()).to(dtype)
            latents.append(e)
            out = model(inputs_embeds=e, past_key_values=past, use_cache=True, output_hidden_states=True)
            past, h, logits = out.past_key_values, _last_hidden(out), out.logits[:, -1:]
    return past, latents, logits


@torch.no_grad()
def generate(model: nn.Module, link: RecursiveLink, tokenizer: Any, context_ids: torch.Tensor, m: int = 80,
             max_new_tokens: int = 256) -> str:
    """Think for m latent steps, then decode greedily."""
    past, _, logits = latent_steps(model, link, context_ids, m)
    tokens: List[int] = []
    next_id = int(logits[0, -1].argmax())
    eos = getattr(tokenizer, "eos_token_id", None)
    for _ in range(max_new_tokens):
        if eos is not None and next_id == eos:
            break
        tokens.append(next_id)
        out = model(input_ids=torch.tensor([[next_id]], device=context_ids.device), past_key_values=past,
                    use_cache=True)
        past = out.past_key_values
        next_id = int(out.logits[0, -1].argmax())
    return tokenizer.decode(tokens, skip_special_tokens=True)


def inner_loss(model: nn.Module, link: RecursiveLink, context_ids: torch.Tensor, answer_ids: torch.Tensor,
               m: int) -> torch.Tensor:
    _, latents, _ = latent_steps(model, link, context_ids, m, track_grad=True)
    pred = torch.cat(latents, dim=1).float().mean(1)
    with torch.no_grad():
        target = model.get_input_embeddings()(answer_ids).float().mean(1)
    return (1 - F.cosine_similarity(pred, target, dim=-1)).mean()


def outer_loss(model: nn.Module, link: RecursiveLink, context_ids: torch.Tensor, answer_ids: torch.Tensor,
               m: int) -> torch.Tensor:
    past, _, first = latent_steps(model, link, context_ids, m, track_grad=True)
    out = model(input_ids=answer_ids, past_key_values=past, use_cache=False)
    # the last latent step predicts the first answer token; the answer predicts the rest
    logits = torch.cat([first, out.logits[:, :-1]], dim=1).float()
    return F.cross_entropy(logits.reshape(-1, logits.shape[-1]), answer_ids.reshape(-1))


def train_link(model: nn.Module, examples: List[Tuple[torch.Tensor, torch.Tensor]], m: int = 80,
               stage: str = "outer", steps: int = 200, lr: float = 5e-4, link: Optional[RecursiveLink] = None,
               log: Any = print) -> RecursiveLink:
    """examples: (context ids [1, T], answer ids [1, A]). The model is frozen; only the
    link learns (AdamW, lr 5e-4 as in the paper)."""
    for p in model.parameters():
        p.requires_grad_(False)
    width = model.get_input_embeddings().weight.shape[1]
    device = next(model.parameters()).device
    link = link or RecursiveLink(width).to(device)
    opt = torch.optim.AdamW(link.parameters(), lr=lr)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=max(1, steps))
    loss_fn = inner_loss if stage == "inner" else outer_loss
    for step in range(steps):
        context_ids, answer_ids = examples[step % len(examples)]
        loss = loss_fn(model, link, context_ids.to(device), answer_ids.to(device), m)
        loss.backward()
        opt.step()
        sched.step()
        opt.zero_grad()
        if log and (step % 20 == 0 or step == steps - 1):
            log(f"  think[{stage}] step {step + 1}/{steps}: loss {loss.item():.4f}")
    return link
