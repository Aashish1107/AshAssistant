# Ash: a local LLM for AshCode — design

**Status: Phase 1 (Tier A) and the Tier B kit are built; see "Decisions" and
"What is built" below.** Every design change still needs your OK first.

## Decisions (29 Dec 2026)

| # | Question | Your answer | Effect |
|---|---|---|---|
| 1 | Tier | A and B | Runtime techniques now, plus the fine-tuning kit; no pretraining |
| 2 | Your PC | Windows 11, 64 GB RAM, 8 GB NVIDIA GPU, 250 GB for Ash | CUDA backend; QLoRA on dense models up to ~8B locally; Ash-Core's MoE fine-tunes need a rented GPU |
| 3 | colibri changes | Yes | Engine patch kept in `ashai/patches/`, applied by AshAI |
| 4 | Embedding runtime | Go ahead | llama.cpp `llama-server --embedding` (CPU) with Qwen3-Embedding-0.6B |
| 5 | Cloud teacher for training data | Later | Training data is local only for now. If Ash ever trains a VL-JEPA, train it on videos |
| 6 | Optimize | Via the papers | The components below |
| – | SSD-tiered KV (SAR) | Skip | At 64 GB the KV cache of Qwen3.6 at 128k is a few GB; no gain on your PC |
| – | mHC | Retrofit experiment | `ashtrain mhc-compare` first; colibri support only if mHC wins |

Training decisions (30 Dec 2026):

| Question | Your answer | Effect |
|---|---|---|
| What Ash-mini is for | Sub-call model | A small fine-tuned model (Qwen3-4B) answers the python tool's `llm_query`/`llm_batch` on its own colibri server, as GPT-5-mini did for GPT-5 in the RLM paper |
| Training data | Local only | `ashbench collect` runs generated tasks and keeps Ash's own passing runs. Ash-mini learns from Ash-Core's sub-call answers in those runs (Ash-Core is the local teacher) |
| Rented GPU | No | Ash-Core (Qwen3.6-35B-A3B) is not fine-tuned. Training covers what fits the 8 GB card: Ash-mini, the decision head, and the mHC and Ash-Think experiments |

## Decisions (2 Jan 2027): Ash-Check, the error checker and reviewer

| Question | Your answer | Effect |
|---|---|---|
| Compiler / build | GCC, CMake | The C++ pack parses GCC, GNU ld, CMake, make and ninja output; fixes are verified with the flags in `compile_commands.json` |
| Where it catches errors | In AshCode and with `ashcode check <command>` | `!` commands and `/check` in AshCode; `ashcode check -- cmake --build build` in any terminal. No automatic shell hook |
| Fixes | Propose them | Fixes are compiled on a scratch copy first and applied only when you say so (`/fix N`, `--fix`) |
| What it reviews | Style only when needed, better approaches once it understands the code, productive code | Review of changed code after a passing build, at most 3 suggestions; the model states what the code is for before suggesting |
| Rules | C++ Core Guidelines, Google, LLVM, plus minimum overhead, no leaks, no duplicate code | Order when they conflict: correct → no leaks → minimum overhead → no duplicate code → Core Guidelines → naming/formatting |
| Google vs LLVM naming | Match each project | The project's own convention is learned from its code; Google style for new projects |
| Exceptions | Allowed | Follows the Core Guidelines; no suggestions to remove exceptions |
| Extra tools | Offer to install | clang-tidy, clang-format, cppcheck, Dr. Memory (Windows) / valgrind (Linux): asked once per tool, installed with MSYS2 pacman or winget after you approve |
| Training data for the checker | Recommended | Later phase: generated broken C++ programs compiled with your GCC; your own errors only when you `/rate` them |

## Decisions (2 Jan 2027): choosing the model, and rules as Markdown

| Question | Your answer | Effect |
|---|---|---|
| Which models | Let the user change the connected model, including Claude and OpenAI through their APIs | `/model` and `ashcode connect`: the local AI, Claude (Anthropic Messages API), OpenAI, or any OpenAI-compatible server; the conversation carries over |
| Rules per language | A Markdown file per language, loaded into the model | `rules/general.md` + `rules/<lang>.md`, overridable per user and per project; in the instructions and Ash-Check's review on every request |
| Fine-tune on every model change | Rules in the instructions plus a rules check instead (recommended) | Claude cannot be fine-tuned through its API; OpenAI jobs cost money and time; local takes hours. The 10-case rules check scores the new model against the rules and points at the rules it misses |
| Where keys live | Windows Credential Manager (recommended) | Keychain on macOS, Secret Service on Linux, a 0600 file only where none exists; `ant auth login` for Claude needs no key |
| Packages | Install the official packages on first connect (recommended) | `anthropic` and `openai`, into `~/.ashcode/pylib`, after asking; AshCode itself stays standard-library only |
| C# | Add Ash-Check for C# | The same pipeline as C++: errors explained, fixes built first, changed code reviewed by `csharp.md` |
| Testing with Claude | Use a Claude API key instead of the local model | A key cannot be stored safely in the cloud session, so `ashcode check --selftest --provider claude` runs the model parts on the user's PC, on sample code, and saves a report |

## What is built

| Component | Paper | Where | Verified |
|---|---|---|---|
| ashbench: 6 self-checking coding tasks, reports, compare | — | `ashbench/` | each task fails unsolved and passes solved; runner end to end |
| Ash-Context: `python` REPL tool, large outputs stored as variables, `llm_query` / `llm_batch`, budgets (20 calls, 64 sub-calls) | RLM | `ashcode/tools/repl.py` | unit tests; on a real colibri gateway with 3 KV slots, the root on slot 0 and a batch on slots 1–2 decoded together (15 rows in 11 steps) |
| KV slots: `ashai start --kv-slots` (default 4) | RLM + SAR | `ashai/memory.py` | real colibri |
| Bounded expert residency: the `lean` profile | SAR | `ashai/memory.py` | existing tests |
| Ash-Sense: llama.cpp embedder on the CPU, `search_code` (BM25 + embeddings, fused by rank), `/watch`, `/index` | VL-JEPA | `ashai/sense.py`, `ashcode/sense.py` | tests with a stand-in embedder; llama.cpp itself not run here (its downloads are blocked in this sandbox) |
| colibri patch: `x_colibri_hidden` "last" / "mean" returns the prompt's pooled hidden state | VL-JEPA | `ashai/patches/0001-qwen36-hidden-states.patch` | real Qwen3.6 engine (tiny model), 1 and 3 slots; colibri's codec tests and 518 gateway tests pass |
| Trajectories, `/rate`, RLM-style dataset builder | RLM | `ashcode/cli.py`, `ashtrain/data.py` | bench run → labelled trajectory → samples |
| QLoRA SFT, `mhc-compare` | RLM recipe, mHC | `ashtrain/sft.py`, `ashtrain/mhc.py` | tiny Qwen3: retrofit within ~1e-5 of base at init, H_res learns, both runs complete |
| Ash-Think RecursiveLink (inner + outer stages) | RecursiveMAS | `ashtrain/latent.py` | tiny Qwen3: loss falls, model stays frozen |
| Decision head (bidirectional InfoNCE) with pure-Python inference | VL-JEPA | `ashtrain/head.py` | synthetic data: >90% held-out accuracy |

| Task generator: 7 families of seeded, self-checking tasks with reference solutions | RLM data recipe | `ashbench/generator.py` | 336 tasks over 2 seeds fail unsolved and pass solved |
| `ashbench collect`: up to N attempts per task, every attempt labelled, resumable, parallel on separate root KV slots | RLM (rejection sampling) | `ashbench/cli.py` | fake-server run: labels, resume, sub-call log |
| Sub-call logging and `ashtrain data --subcalls` (Ash-mini's distillation set) | RLM | `ashcode/tools/_repl_worker.py`, `ashtrain/data.py` | end to end |
| Ash-mini: `ashai mini install/use/start/stop`, VRAM split (3 GB Ash-mini, the rest Ash-Core) | RLM | `ashai/mini.py` | a tiny Ash-mini served by colibri's qwen36 engine answered AshCode's `llm_batch`; the root model got none |
| `ashtrain export`: LoRA merge, llama.cpp GGUF conversion, Q4_K_M, deploy | — | `ashtrain/export.py` | tiny Qwen3: sft → export → coli import → serve → answers |
| Ash-Check: GCC/ld/CMake/make/ninja/runtime/sanitizer/valgrind/Dr. Memory parsing, cascades folded, 64 error codes with explanations, fixes compiled before they are shown, link-error search of the project, review of changed code by rule order (clang-tidy, cppcheck, own checks, duplicates, project naming, the model's intent and suggestions) | — | `ashcode/check/` | 16 tests on real GCC 13, CMake/Ninja, ASan/LSan/UBSan and valgrind output captured here; fixes verified with real g++; Dr. Memory and MinGW formats from their documented output, not yet run on Windows |
| Model providers: Claude through the Anthropic Messages API (official `anthropic` package: streaming, adaptive thinking with progress updates, eager tool-input streaming with schema checks, prompt caching, server-side compaction and refusal fallback, append-only history with system-message notes, edited-history recovery), OpenAI (official `openai` package), any OpenAI-compatible server; `/model`, `/connect`, `/effort`, cost in the footer; keys in the OS credential store | — | `ashcode/providers/`, `credentials.py`, `agent.py` | 27 tests: message translation, capabilities, prices, key store, project-settings safety, the agent with a Claude-like client (history only grows, refusal, cut-off and malformed tool calls), the real Claude client against a stand-in Messages API (SSE) and the real OpenAI client against a stand-in server; driven in a pseudo-terminal with the stand-in Claude. Not run against the real Anthropic or OpenAI APIs (no keys here); Credential Manager code not yet run on Windows |
| Ash-Check for C#: MSBuild/csc/mcs/NuGet/SDK diagnostics (csc found with vswhere on Windows; fixes of csc programs checked with the user's own csc command), unhandled exceptions (incl. inner exceptions and stack overflows), dotnet test failures (xUnit, NUnit, MSTest formats), 73 catalog entries S01xx–S06xx, fixes built on a scratch copy (restore once, incremental builds), review of changed code (analyzers mapped to the rule order, own checks, duplicates, learned naming, the model with csharp.md); `ashcode check --selftest` for trying a model on sample code | — | `ashcode/check/dotnet.py`, `catalog_cs.py`, `cs_fixes.py`, `cs_review.py`, `selftest.py` | 23 tests on output captured from the .NET 8 SDK (build, run, test, NuGet, project errors), Roslyn csc and Mono's mcs and runtime; fixes and a git-based review verified with real `dotnet build`; the self-test driven end to end against a stand-in Claude API with real dotnet and g++. Not yet run on Windows or against the real Claude API |
| Rules files and the rules check: `rules/general.md`, `rules/cpp.md`, `rules/csharp.md`, overrides per user and project, in the instructions and Ash-Check's review; 10 cases each for C++ and C#, scored per model and rules version | — | `ashcode/rules/` | tests for loading, overrides, aliases, detection (incl. `*.csproj`), scoring and full checks with a scripted model; the C# cases compiled with .NET 8 and its recommended analyzers. The real score of any real model is still to be measured. Ash-Check's build-error parsing and review of changed code are still C++ only |
| AshCode session screen: bordered input box, `/` and `@` menus, type-ahead queue, Esc to interrupt, Shift+Tab modes, permission menus, numbered diffs, Esc Esc rewind, custom commands; themes dark (black and red) and light (white, blue, cyan) | — | `ashcode/tui.py`, `theme.py`, `term.py`, `markdown.py` | 26 unit tests; driven in a pseudo-terminal against the scripted server in both themes (menus, streamed Markdown, an edit approved in the dialog and applied, mode switch, queued message, theme picker). Not yet run on Windows |

Not yet measured: anything on your real model and PC. Run `ashbench` first, then
turn techniques on or off one at a time and compare runs.

Two deviations from the papers, both recorded in the code:

- the mHC retrofit wraps whole decoder layers, where the paper wraps attention and the MLP separately, and its mixing starts soft rather than at the identity;
- Ash-Think places its latents after the cached context, where the paper puts them before the question.

Ash is the model side of AshCode: what generates code, calls tools and reads your
repository, running entirely on your PC. This proposal combines five papers. One
agent read each paper in full; their findings are summarized here, with the
paper's own numbers kept apart from our inferences.

## 1. What the five papers offer Ash

| Paper | What it is | What Ash gets from it | What it costs |
|---|---|---|---|
| **mHC: Manifold-Constrained Hyper-Connections** (DeepSeek, 2512.24880) | A residual-stream architecture: 4 parallel streams mixed by doubly stochastic (Sinkhorn) matrices, so deep models train stably | Better quality at the same active parameters. At 27B MoE: BBH 43.8→51.0, DROP 47.0→53.9, GSM8K 46.7→53.8, MMLU 59.0→63.4. Nearly free at inference: KV cache unchanged, <0.5% extra FLOPs | Only proven when **pretraining from scratch** (+6.7% training time). No retrofit onto existing models has been shown. Lab-scale compute |
| **Recursive Language Models** (MIT, 2512.24601) | A runtime method: a huge input lives as a variable in a Python REPL; the model writes code to slice it and calls `llm_query` on pieces | Inputs more than 10× beyond the context window. Each call stays small (less prefill, smaller KV), which is the main cost on a PC. Biggest wins on information-dense tasks: OOLONG-Pairs 58–76 vs ~5 for coding agents | No training needed (an optional SFT took 48 H100-hours at 8B scale). Many sequential sub-calls are slow unless batched |
| **VL-JEPA** (Meta FAIR, 2512.10942) | A vision-language model that predicts the *embedding* of an answer, not its tokens, and decodes text only when needed | Two transferable patterns. (1) A small embedding model for retrieval and for "wake the big model only when something meaningfully changed" (2.85× fewer decodes in their video setting, measured offline). (2) Classification-type agent decisions (which tool? done? relevant file?) as one dot product instead of a decode | Its own training is lab-scale (24×8 H200, 4 weeks). The authors say it is not a replacement for tool use or agentic work |
| **SAR: Sequential Aggregation and Rematerialization** (Intel, 2111.06483) | Memory-bounded GNN training: fetch one partition at a time, accumulate, free; exact streamed softmax with a running max | Principles for Ash's memory scheduler: a hard residency budget (dense part + a few expert/KV slots + one prefetch slot), exact merging of streamed pieces (MoE gated sums, KV blocks via running-max softmax), and batching all work per resident block | Engine-level work, one developer, weeks. GNN/CPU evidence only, no LLM results |
| **Recursive Multi-Agent Systems** (Stanford et al., 2604.25917) | Frozen models pass hidden states in a loop ("latent thoughts", m≈80) instead of text; only small link adapters are trained | A possible "think harder" mode. LiveCodeBench 38.1→42.5 going from 0 to 80 latent steps (in their multi-agent setup) | Never tested as a single model, on long context, tools or agentic coding. Speedups are only against a text version of itself. Training backpropagates through every agent, so it is feasible only on small dense models |

What colibri already has, so we don't rebuild it:

- async expert loading while others compute;
- reading each expert once per batch of positions;
- KV prefix reuse;
- MTP speculative decoding;
- flash attention on its CUDA paths;
- `--kv-slots N`: up to 16 conversations decoded *together*, so each expert read from disk serves all of them. That is exactly what RLM's parallel sub-calls need.

## 2. The big decision: what kind of "Ash"

| Tier | What Ash is | Which papers it can use | Cost |
|---|---|---|---|
| **A. No training** | An open MoE model on colibri (Qwen3.6-35B-A3B by default), plus new AshCode/colibri runtime features | RLM (fully), SAR (fully), VL-JEPA patterns (with an off-the-shelf embedding model) | Your PC only |
| **B. Fine-tune** | Tier A, plus Ash fine-tuned on AshCode's own trajectories, a decision head and an experimental latent-think adapter | + RLM's SFT recipe, VL-JEPA-style InfoNCE head, RecursiveMAS link (prototype) | One consumer GPU for small parts; rented GPUs (tens of GPU-hours) for the SFT |
| **C. Pretrain** | A new MoE model with the mHC architecture, trained from scratch | + mHC | Lab budget: the paper's scaling runs span about 10²¹–10²² FLOPs (our estimate from its plot); even the smallest is months on one consumer GPU |

**My recommendation:** build Tier A now, prepare Tier B, and leave Tier C until there is a training budget. In Tier A, mHC appears only as "engine support ready" (about 300 lines of C) in case an mHC model is ever trained or released. *Decision 1.*

## 3. Ash's components (Tier A, with Tier B hooks)

### 3.1 Ash-Core: the generator
- Stays on colibri, with the model AshAI picks for your hardware.
- Started with `--kv-slots` so sub-calls can run in parallel.
- Tier C would replace this with an mHC MoE.

### 3.2 Ash-Context: unbounded inputs (from RLM)
- Today AshCode cuts long tool output to 30k characters (head and tail). Instead, a large output, file or repo dump is stored **as a variable** in a persistent, sandboxed Python REPL. The model sees only its size and a preview.
- A new `python` tool (permission kind: exec, so it asks first) runs code in that REPL, with:
  - `llm_query(prompt)` → str;
  - `llm_batch([prompts])` → [str], sent on different colibri KV slots so one expert read serves the whole batch;
  - `print()` output truncated before it reaches the model.
- AshCode itself stays the root loop, so RLM's FINAL()/FINAL_VAR() markers aren't needed. The paper found those brittle anyway.
- Limits:
  - depth 1 (sub-calls are plain model calls);
  - at most 20 REPL iterations per task;
  - a sub-call budget and a timeout per call.
- Why it's worth it: the paper (v3) shows coding agents that offload context to files already match RLM on retrieval-like tasks. The REPL plus sub-calls adds the most on dense, whole-input work: reviewing a whole repository, summarizing every failure in a huge test log, cross-referencing many files.

### 3.3 Ash-Sense: a small embedding sidecar (from VL-JEPA)
- A ~300M–600M embedding model (EmbeddingGemma-300M or Qwen3-Embedding-0.6B; both worked as VL-JEPA's text encoder). Uses:
  - code retrieval: fewer, better-chosen tokens go into the prompt;
  - watch mode: follow a build, test or dev-server log and wake Ash only when the log's meaning changes.
- Tier B: a decision head on Ash-Core's pooled hidden states, trained with InfoNCE on AshCode logs, for "which tool next / done? / relevant?". Needs a small colibri API that returns pooled hidden states.
- colibri runs no embedding models today, so this needs a runtime. *Decision 4.*

### 3.4 Ash-Memory: the scheduler rules (from SAR)
- A hard residency budget: dense weights + N expert slots + 1 prefetch slot, so RAM use is predictable. This extends AshAI's lean/balanced/speed profiles.
- Exact streamed aggregation:
  - MoE outputs are gated sums (SAR's zero-overhead case);
  - attention over a **tiered KV cache** (VRAM → RAM → SSD) merges per-block partials with the running-max softmax.
  - This would let a 16 GB PC hold 128k-token contexts, slower but exact. It is the main engine gap.
- Batch per resident block: during prefill and speculative verification, run every token that needs a loaded expert or KV block before freeing it. colibri does this for experts; it needs extending to KV blocks.
- These are changes to colibri's C code. *Decision 3.*

### 3.5 Ash-Think: latent reasoning (from RecursiveMAS), experimental
- A single-model "think harder" mode: about 80 latent steps fed back as embeddings before the answer, with the latents placed *after* the cached context so KV reuse survives.
- The paper never tested this single-model form, so it starts as a PyTorch prototype on a small dense model and earns its place only if it beats normal thinking on AshCode tasks.
- Tier B only.

## 4. Phases

1. **Measure first:** a small AshCode eval set (real edit, fix and test tasks on sample repos) with time, tokens and success rate. Several techniques above are unproven on agentic coding, so each must beat this baseline.
2. **Phase 1 (Tier A, mostly Python in this repo):**
   - Ash-Context (REPL tool, `llm_batch` on KV slots, budgets);
   - `ashai start --kv-slots`;
   - Ash-Memory residency budget in the memory profiles;
   - Ash-Sense retrieval if Decision 4 allows.
3. **Phase 2 (colibri engine, C):**
   - tiered KV with exact block merging;
   - pooled-hidden-state API;
   - mHC support stub.
   - These are upstream PRs or a fork. *Decision 3.*
4. **Phase 3 (Tier B):**
   - log AshCode trajectories;
   - rejection-sampled SFT (RLM recipe: about 1K samples, batch 64, 300 steps);
   - InfoNCE decision head;
   - Ash-Think prototype.
5. **Phase 4 (Tier C):** an mHC pretraining plan, only with a compute budget.

## 5. Open questions (decisions)

1. **Tier:** A, B or C (recommended: A now, B next)?
2. **Your PC:** RAM, GPU and VRAM, free disk, Windows version. This decides the model, the KV-slot count and whether tiered KV matters.
3. **colibri changes:** may Ash patch colibri's C engine (fork or upstream PRs), or should Ash stay in this repo's Python only (Phase 1)?
4. **Dependencies:** AshCode is standard-library-only today. Ash-Sense needs an embedding runtime. Options:
   - a Python package such as onnxruntime;
   - llama.cpp's embedding server;
   - skip Sense for now.
5. **Training data and teacher (Tier B):** may trajectories come from a cloud teacher model, which means code leaves your PC, or local-only?

Sources: arXiv 2512.24880, 2512.24601, 2512.10942, 2111.06483, 2604.25917 (read in full); colibri docs (api.md "Isolated KV contexts", ENVIRONMENT.md, README "How it works").
