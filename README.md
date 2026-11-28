# AshAssistant

Your own local AI coding setup, with nothing sent to the cloud:

- **AshCode** (`ashcode`) is a coding agent for your terminal, in the style of Claude Code. It reads your code, edits files, runs commands and tests, and keeps a plan. It asks before changing anything.
- **AshAI** (`ashai`) runs the local model. It drives [colibri](https://github.com/JustVugg/colibri), an engine for mixture-of-experts (MoE) models. colibri keeps only the experts ("nodes") each token needs in memory and streams the rest from your SSD, so models much larger than your RAM run on an ordinary PC.
- **Ash shell** (`python main.py`) is the original Ash shell. `ash <request>` now asks the local model for the shell command and asks you before running it.

Everything uses only the Python standard library (Python 3.9 or newer). It works on Windows, macOS and Linux.

## Quick start

```bash
git clone https://github.com/Aashish1107/AshAssistant
cd AshAssistant
pip install -e .          # adds the `ashcode` and `ashai` commands (or use: python -m ashcode)

ashcode setup             # = ashai install: colibri + the best model for this PC (asks before downloading)
cd your/project
ashcode                   # starts the local model by itself and opens the session
```

`ashcode setup` does the following:

1. It looks at your machine: RAM, disk, CPU and GPU.
2. It downloads colibri into `~/.ashcode/colibri`.
3. It asks colibri's estimator how fast each model would run on your machine, then picks the best model for a coding agent.
4. It shows you the choice and asks before downloading anything.
5. It runs colibri's setup, which builds the engine for your CPU or GPU (CUDA or Vulkan) and downloads the model. You can stop at any time; rerunning resumes the download.

colibri never runs `sudo`. If a GPU package is missing, it prints the exact command to install it.

> **Windows:** install [Python 3](https://www.python.org/downloads/) and [Git](https://git-scm.com/downloads). For a GPU build, colibri also uses MSYS2. Without it, colibri downloads a prebuilt engine that runs on the CPU and on Vulkan GPUs. On WSL, keep the models on the Linux disk (the default, `~/colibri-models`), not under `/mnt/c`.

## Which model? "The best free local model"

AshCode needs a model that can **call tools**. AshAI only considers colibri models whose engine supports tool calling: GLM, DeepSeek V4, Kimi K3, MiMo, Qwen3.6 and Qwen3.8. Inkling and OLMoE are excluded because they have no tool calls. From those it takes the **most capable model that still runs at a usable speed for an agent on your PC**:

| Your PC | What AshAI picks | Why |
|---|---|---|
| 16–32 GB RAM, no big GPU | **Qwen3.6-35B-A3B** (23 GB, Apache 2.0) | thinking + tools, 3B active of 35B; 6–14 tok/s on a CPU |
| 8 GB+ NVIDIA card | Qwen3.6-35B-A3B, hot experts on the card | 11–30 tok/s |
| 24 GB card + 64 GB RAM | **Qwen3.8-Flash-Next** UD-IQ3/IQ2 (80–88 GB) | 125B MoE, 41–56 tok/s on colibri's measured box |
| huge disk, patience | `--profile max`: **GLM-5.2** (744B, MIT) or **Kimi K3.1 Pro** (2.8T) | the strongest open models; experts stream from the SSD at roughly 0.1–2 tok/s |

```bash
ashai models              # every tool-calling model vs. this machine, with speed estimates
ashai install --profile fast|balanced|max
ashai install --model qwen3-coder-30b      # or choose one yourself
```

## How colibri keeps only the needed nodes in memory

An MoE model routes each token through a few experts per layer. For example, Qwen3.6-35B-A3B uses 8 of its 256 experts, about 3B of its 35B parameters. colibri handles the weights like this:

- The dense part (attention, shared experts, embeddings) stays in RAM.
- The routed experts form a cache over the disk: a per-layer LRU of expert slots.
- An optional pinned "hot set" holds the experts your own work uses most, learned from your routing history.
- A GPU, if you have one, holds the hottest experts.

Placement only changes speed. The model's output stays the same.

`ashai start --memory <profile>` (AshCode uses the saved profile when it starts the model):

| Profile | Keeps in memory | colibri knobs |
|---|---|---|
| `lean` | only the experts the current tokens route to, in a fixed small per-layer cache | `CAP_RAISE=0 AUTOPIN=0`, no `--auto-tier` |
| `balanced` (default) | a cache sized by colibri's planner to your free RAM/VRAM, plus your learned hot experts | `--auto-tier PIN=auto` |
| `speed` | a large pinned hot set (half the free RAM), so the disk mostly drops out | `--auto-tier PIN=auto PIN_GB=…` |

Fine-tuning options: `--ram GB` (RAM budget for experts), `--cap N` (slots per layer), `--pin-gb G`, `--prefetch` (router-lookahead, `PILOT=1`), `--direct` (O_DIRECT reads; measure it on your drive). `ashai plan` shows where each part lives (VRAM, RAM or disk). `ashai tune` measures and saves the fastest safe settings for your machine. Add `--save` to `start` to remember the profile.

Other `ashai` commands: `doctor`, `status`, `stop`, `logs`, `update`.

## Using AshCode

```
ashcode                         interactive session in the current folder
ashcode "fix the failing test"  start with a first message
ashcode -p "explain src/app.py" print mode: answer and exit (pipe-friendly: git diff | ashcode -p "review")
ashcode -c / ashcode -r [id]    continue / resume a saved conversation
ashcode --mode plan             read-only: investigate and propose, change nothing
ashcode --base-url http://localhost:11434/v1 --model qwen3-coder   any OpenAI-compatible server (Ollama, LM Studio, llama.cpp...)
```

**Tools:** `read_file`, `write_file`, `edit_file` (exact, unique replacements, several at once), `bash` (PowerShell or cmd on Windows; the working directory persists between calls), `glob`, `grep` (uses ripgrep when installed), `list_dir`, `web_fetch`, `todo_write`.

**Permissions:** reading is always allowed. Edits, commands and web fetches ask first, showing a diff or the command. Answer *2* to always allow that kind of command in this project; the rule is saved to `.ash/settings.local.json`. Modes (`/mode`): `default`, `accept-edits`, `plan` (read-only), `yolo` (never ask; use it in a sandbox). Simple read-only commands such as `git status` or `ls` run without asking.

**In the session:** `/help`, `/clear`, `/compact`, `/mode`, `/model`, `/think on|off`, `/status`, `/init` (writes an `ASH.md` describing your project), `/memory`, `/todos`, `/resume`, `/permissions`, `/ai status|start|stop`. Shortcuts:

- `!cmd` runs a command yourself and shares its output with AshCode.
- `#note` adds a note to ASH.md.
- `@file` attaches a file's contents.
- Ctrl+C interrupts.

**Project memory:** `ASH.md` in the project root, or `AGENTS.md` / `CLAUDE.md`, plus `~/.ashcode/ASH.md`, is added to the instructions of every session.

### Built for local models

- **Small, stable prompt.** The system prompt plus tool schemas is about 1,800 tokens, compared with 5,000–14,000 for other agent CLIs. It is byte-identical across turns, so colibri's KV-prefix cache only reads what is new. Past reasoning is sent back (`preserve_thinking`) so Qwen3.6's cache keeps matching.
- **Tool calls from imperfect models.** If the server refuses native tools, AshCode falls back to text tool calls (`<tool_call>` blocks). It also salvages calls a model wrote as text, accepts sloppy JSON, maps common tool-name aliases, and stops a model that repeats the same failing call.
- **Context handling.** The context window is read from the server. When it gets close to the limit, AshCode compacts the conversation into a model-written summary (reusing the KV cache); after `context_length_exceeded` it compacts and retries.
- **Responsive.** It streams answers and reasoning, shows a spinner with the elapsed time while the model reads a long prompt, and Ctrl+C works on Windows too.

## Settings

`~/.ashcode/settings.json` (user), `.ash/settings.json` (project) and `.ash/settings.local.json` (personal). Environment variables `ASHCODE_BASE_URL`, `ASHCODE_MODEL`, `ASHCODE_API_KEY`. Main keys:

```json
{
  "base_url": "http://127.0.0.1:8000/v1",
  "model": "",
  "permission_mode": "default",
  "permissions": {"allow": ["bash(npm test:*)", "edit_file(src/**)"], "deny": ["bash(rm:*)"]},
  "tool_mode": "auto",
  "thinking": null,
  "local_ai": {"memory_profile": "balanced", "colibri_dir": "", "models_dir": ""}
}
```

## Layout

```
ashcode/   the agent: cli.py (REPL, slash commands), agent.py (loop, compaction), llm.py (streaming
           OpenAI client, tool-call parsing), tools/ (files, shell, search, web, todo),
           permissions.py, prompts.py, session.py, ui.py
ashai/     the local AI: hardware.py, catalog.py (model choice), memory.py (expert-memory
           profiles), colibri.py (install/start/stop), cli.py
tests/     unittest suite with a scripted OpenAI-compatible streaming server
main.py, AshAssistant.py   the Ash shell
```

Run the tests with `python -m unittest discover -s tests -t .`.

AshAI has also been run against a real colibri checkout: the catalog estimator, `coli serve` started with the lean and balanced memory profiles, AshCode's tool-calling requests accepted by colibri's gateway, auto-start and `stop`. That run used a tiny generated test model, not a downloaded one.
