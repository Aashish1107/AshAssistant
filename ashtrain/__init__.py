"""ashtrain: Ash's Tier B kit, fine-tuning on AshCode's own work.

  data      trajectories -> SFT samples, filtered the way "Recursive Language
            Models" (arXiv 2512.24601) built RLM-Qwen3-8B: keep successful,
            multi-turn trajectories; one sample per assistant turn; drop broken turns.
  sft       LoRA / QLoRA fine-tuning (8 GB NVIDIA: up to ~8B dense in 4-bit;
            Ash-Core's 35B MoE needs a rented GPU).
  mhc       the mHC retrofit experiment (arXiv 2512.24880): n residual streams mixed
            by Sinkhorn-projected doubly stochastic matrices, initialised to be
            exactly the base model.
  latent    Ash-Think (arXiv 2604.25917): a RecursiveLink that feeds the last hidden
            state back as the next input embedding for m latent steps.
  head      the decision head (VL-JEPA, arXiv 2512.10942): InfoNCE from Ash-Core's
            pooled hidden state to label embeddings.

Everything but `data` needs PyTorch (see requirements-train.txt).
"""

__version__ = "0.1.0"
