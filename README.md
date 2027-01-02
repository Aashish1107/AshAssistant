# AshAssistant

Your own local AI coding setup, with nothing sent to the cloud:

- **AshCode** (`ashcode`) is a coding agent for your terminal, in the style of Claude Code. It reads your code, edits files, runs commands and tests, and keeps a plan. It asks before changing anything.
- **AshAI** (`ashai`) runs the local model. It drives [colibri](https://github.com/JustVugg/colibri), an engine for mixture-of-experts (MoE) models. colibri keeps only the experts ("nodes") each token needs in memory and streams the rest from your SSD, so models much larger than your RAM run on an ordinary PC.
- **Ash** is the local AI behind AshCode: the model on colibri plus techniques from five research papers (see [Ash](#ash-techniques-from-the-papers) and [docs/ASH_DESIGN.md](docs/ASH_DESIGN.md)).
- **ashbench** measures AshCode on small coding tasks; **ashtrain** fine-tunes Ash on AshCode's own work.
- **Ash shell** (`python main.py`) is the original Ash shell. `ash <request>` now asks the local model for the shell command and asks you before running it.

AshCode, AshAI and ashbench use only the Python standard library (Python 3.9 or newer); ashtrain needs PyTorch. It works on Windows, macOS and Linux.

## Start AshCode with a double-click (Windows)

Double-click **`AshCode.exe`** in the AshAssistant folder. A terminal window opens and asks which project to work on (recent projects first, or browse to a folder), then AshCode starts there.

- The first time, it offers to add AshCode to the **Start menu** and the **desktop**, an **"Open AshCode here"** entry to folders' right-click menu (on Windows 11 under "Show more options"), and an **AshCode profile in Windows Terminal** with AshCode's colours. After that, start it from any of those.
- No Python yet? AshCode.exe offers to install it with winget (Python 3.12, about a minute).
- No model yet? It offers to set up the local AI or to try the demo.
- `git pull` updates AshCode; the exe stays the same. `ashcode remove-windows` removes the shortcuts and menu entries; `ashcode setup-windows` adds them again.

The launcher is a small C program (`windows/launcher.c`, icon `windows/ashcode.ico`). Rebuild it with `windows\build.cmd` (MinGW GCC) or `windows/build.sh` (cross-compiling on Linux).

## Quick start

```bash
git clone https://github.com/Aashish1107/AshAssistant
cd AshAssistant
pip install -e .          # adds ashcode, ashai, ashbench, ashtrain (or use: python -m ashcode)

ashcode setup             # = ashai install: colibri + the best model for this PC (asks before downloading)
ashai sense install       # optional: the small embedding model for code search and /watch (~0.6 GB)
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

## Choose the model: local, Claude or OpenAI

AshCode talks to one model at a time, and `/model` switches it mid-conversation (the conversation stays):

| Provider | What you need | Your code |
|---|---|---|
| **Local AI** (default) | `ashcode setup` installs colibri and an open model | stays on this computer; free |
| **Claude** (Anthropic API) | `ashcode connect claude`: browser sign-in with Anthropic's `ant` tool, or an API key from platform.claude.com | sent to Anthropic; billed per request |
| **OpenAI API** | `ashcode connect openai`: an API key | sent to OpenAI; billed per request |
| **Any OpenAI-compatible server** | `/connect server`: a URL (Ollama, LM Studio, vLLM, OpenRouter…) and a key if it needs one | wherever that server is |

```bash
ashcode connect claude            # ant auth login   # or an API key (kept in Windows Credential Manager)
ashcode --provider claude         # start with Claude (the default model is claude-opus-5-6)
ashcode --model claude-sonnet-5-6 # a model id picks its provider
```

Inside AshCode: `/model` (a menu of every model you can use, grouped by provider), `/model claude-haiku-5-5`, `/connect`, `/effort low|medium|high|xhigh|max` (how hard cloud models think: cost and speed), `/cost`.

- **Keys** go into the system's credential store: Windows Credential Manager, the macOS Keychain or the Linux keyring; never into AshCode's files. `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` work too, and `ant auth login` needs no key at all. A project's `.ash/settings.json` can choose a provider, but cannot change where a key is sent.
- **You always see it.** The first time you pick a cloud provider AshCode asks whether to send your code there. While one is in use, the footer shows ☁, the model and the running cost (an estimate from the usage each answer reports).
- **Packages.** Claude and OpenAI use their official Python packages (`anthropic`, `openai`). AshCode installs them the first time you connect, into `~/.ashcode/pylib`, after asking. They need Python 3.10 or newer; the local AI does not need them.
- **Claude specifics.** Adaptive thinking with the progress notes Claude writes between tool calls shown as it works; prompt caching (the rules and instructions are read at a tenth of the price after the first request or less); Anthropic's server-side compaction instead of AshCode's own summaries; server-side fallback when a safety classifier declines (AshCode says which model continued); a history that only grows, as Claude requires (when the folder or instructions change mid-conversation, AshCode appends a note rather than editing earlier turns). `claude-opus-5-6` and `claude-fable-5-2` need 30-day data retention on your Anthropic organization; use `claude-opus-5-5` under zero data retention.

## Coding rules, per language, as Markdown

The rules every model follows are plain Markdown files, given to the model with every request (in its instructions and in Ash-Check's reviews):

```
ashcode/rules/general.md     the rule order for every language: correct → no leaks → minimum overhead
                             → no duplicate code → the language's guidelines → the project's style
ashcode/rules/cpp.md         what that means in C++: RAII, copies, Core Guidelines, exceptions allowed,
                             Google/LLVM naming only for projects without their own
ashcode/rules/csharp.md      what that means in C#: using/IDisposable, async rules, allocations,
                             .NET design guidelines, exceptions allowed, Microsoft naming only for
                             projects without their own
~/.ashcode/rules/<lang>.md   your version, for all projects
.ash/rules/<lang>.md         a project's version (commit it to share it)
```

The first that exists wins. A project gets a language's rules when it has that language's files or its project file (`CMakeLists.txt`, `*.csproj`, `*.sln`). `/rules` shows which files are in use, `/rules edit cpp` (or `/rules edit c#`) copies the current one to your folder or the project's and opens it, and a new language is a new file (`python.md`, `rust.md`…) with `extensions:` and `markers:` in its header.

**The rules check, instead of fine-tuning.** Fine-tuning every time the model changes is not possible for Claude (it cannot be fine-tuned through the API), slow and paid for OpenAI, and takes hours for a local model; and a model follows rules given in its instructions right away. So when you switch models, AshCode offers the **rules check**: 10 small reviews with known answers in the project's language, C++ or C# (a leak, needless copies or allocations, an O(n²) lookup, duplicated code, an off-by-one, a naming slip, guideline issues, a leak that must be reported before a naming slip, and two pieces of good code that should get no suggestions; the C# cases compile cleanly with .NET 8, and its analyzers warn only where a case expects a finding). It shows the score, the rules the model missed and how to make them clearer in the file, and the real cost (estimates: about $0.35 on Claude Opus 5.6, $0.16 on Sonnet 5.6, a cent on Haiku 5.5; free on the local AI). `/rules check` runs it any time; results are kept per model and rules version, and AshCode mentions when a rules file changed since the last check. For the local model, ashtrain can still fine-tune, with the same rules file and this check as its test.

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

## Ash: techniques from the papers

Five papers were read in full; what each gives Ash, and what was decided, is in [docs/ASH_DESIGN.md](docs/ASH_DESIGN.md).

| Technique | Paper | What it does on your PC |
|---|---|---|
| **Ash-Context** | Recursive Language Models (2512.24601) | A `python` tool with a persistent REPL. Tool outputs over 12k characters are stored as variables (`out_1`, …) with a preview instead of filling the prompt. `llm_batch([...])` sends pieces to the model in parallel; on colibri they run on separate KV slots that are decoded together, so each expert read from the disk serves the whole batch. |
| **KV slots** | RLM + SAR (2111.06483) | `ashai start --kv-slots N` (default 4). Your conversation keeps slot 0, so sub-calls never evict its cache. |
| **Bounded memory** | SAR | The `lean` memory profile keeps a fixed number of expert slots per layer plus prefetch, so RAM use never grows. |
| **Ash-Sense** | VL-JEPA (2512.10942) | A 0.6B embedding model (llama.cpp, on the CPU, so the GPU stays with Ash). `search_code` ranks code by meaning plus keywords; `/watch <cmd>` wakes AshCode only when a command's output changes meaning or shows an error. Without the embedder, search falls back to keywords. |
| **Hidden states** | VL-JEPA | Ash's patch to colibri (`ashai/patches/`, applied by AshAI) adds `x_colibri_hidden`: the model's pooled hidden state for a prompt, which the decision head uses. |
| **Ash-mini** | RLM | A small model (Qwen3-4B) that answers the python tool's sub-calls on its own colibri server (`ashai mini`), fine-tuned on the main model's sub-call answers from passing runs (local distillation). |
| **Fine-tuning** | RLM recipe | `ashbench collect` keeps Ash's passing runs on generated tasks; `ashtrain data` + `sft` + `export` train Ash-mini and deploy it. |
| **mHC retrofit** (experiment) | mHC (2512.24880) | `ashtrain mhc-compare`: the same fine-tune with and without Manifold-Constrained Hyper-Connections; colibri gets engine support only if mHC wins. |
| **Ash-Think** (experiment) | RecursiveMAS (2604.25917) | `ashtrain think`: a RecursiveLink that lets a small model think in latent steps before answering. |
| **Decision head** | VL-JEPA | `ashtrain head`: picks "which tool next / done?" from Ash's hidden state with one dot product instead of generating text. |

### Measure, then train

```bash
ashbench run --label baseline                      # 6 self-checking tasks against your model
ashbench run --label no-repl -- --tool-mode native # pass AshCode options after --
ashbench compare ~/.ashcode/bench/<a>.json ~/.ashcode/bench/<b>.json
```

On your PC (64 GB RAM, 8 GB NVIDIA), training stays local and fits the 8 GB card. Ash-Core (the 35B MoE) is used as it is; what gets trained is **Ash-mini**, the small model that answers the python tool's sub-calls. One command runs the whole loop and resumes where it stopped:

```bash
pip install torch --index-url https://download.pytorch.org/whl/cu128
pip install -e ".[train]"
ashtrain pipeline          # preflight, baseline, collect, data, train Ash-mini, deploy, re-bench
```

The same steps by hand:

```bash
# 1. Ash-mini, untrained at first: Qwen3-4B on a second colibri server (3 GB of the card)
ashai mini install

# 2. Collect training data: Ash runs generated tasks; passing runs are kept (resumable, leave it overnight)
ashbench collect --count 300 --attempts 2 --parallel 2

# 3. Train Ash-mini on Ash-Core's sub-call answers from passing runs, then swap it in
pip install torch --index-url https://download.pytorch.org/whl/cu128
pip install -e ".[train]"
ashtrain check
ashtrain data --subcalls --out mini.jsonl
ashtrain sft --model Qwen/Qwen3-4B --data mini.jsonl --out runs/mini --load-4bit
ashtrain export --base Qwen/Qwen3-4B --adapter runs/mini/adapter --out runs/mini --deploy
ashai mini stop && ashai mini start

# 4. Did it help? Compare benchmark runs before and after
ashbench run --label after-mini

# Experiments on the same card
ashtrain data --out sft.jsonl                                   # whole trajectories (RLM-style filter)
ashtrain mhc-compare --model Qwen/Qwen3-4B --data sft.jsonl --out runs/mhc --load-4bit
ashtrain head --out head.json                                   # decision head on Ash-Core's hidden states
```

Training data comes from `ashbench collect`, which labels each run by its task's check, and, if you turn on `"trajectories": {"enabled": true}`, from your own sessions rated with `/rate good|bad`. Everything stays on your PC.

## Using AshCode

```
ashcode                         interactive session in the current folder
ashcode "fix the failing test"  start with a first message
ashcode -p "explain src/app.py" print mode: answer and exit (pipe-friendly: git diff | ashcode -p "review")
ashcode -c / ashcode -r [id]    continue / resume a saved conversation
ashcode demo                    try it without a model (scripted answers, sample project)
ashcode --mode plan             read-only: investigate and propose, change nothing
ashcode --base-url http://localhost:11434/v1 --model qwen3-coder   any OpenAI-compatible server (Ollama, LM Studio, llama.cpp...)
```

**Tools:** `read_file`, `write_file`, `edit_file` (exact, unique replacements, several at once), `bash` (PowerShell or cmd on Windows; the working directory persists between calls), `glob`, `grep` (uses ripgrep when installed), `search_code` (meaning + keywords), `list_dir`, `web_fetch`, `todo_write`, `python` (Ash-Context REPL with `llm_query` / `llm_batch`).

**Permissions:** reading is always allowed. Edits, commands and web fetches ask first, showing a diff or the command. Answer *2* to always allow that kind of command in this project; the rule is saved to `.ash/settings.local.json`. Modes (`/mode`): `default`, `accept-edits`, `plan` (read-only), `yolo` (never ask; use it in a sandbox). Simple read-only commands such as `git status` or `ls` run without asking.

**No model yet?** `ashcode demo` (or `python -m ashcode demo`) opens the real AshCode in a small sample project with a scripted stand-in model, so you can try the screen, tools, permission prompts and commands first. Try "explain cart.py", "fix the failing test" and "write a long answer" (then Esc).

### The session screen

In a terminal, AshCode draws a live screen: the conversation scrolls above, and a bordered input box stays at the bottom with a status line under it (permission mode on the left; model and context use on the right). While AshCode works, an ember spinner shows the elapsed time and tokens so far.

- **Commands without `!`.** A line that looks like a command (`dir`, `cd src`, `git status`, `cmake --build build`, `.\build\shop.exe`) runs in your shell (PowerShell on Windows); anything that reads like a sentence goes to AshCode. While you type, the box shows which: a shell-coloured border and a `PS>` prompt mean it will run. **Tab** flips the current line the other way. Words that are also English (make, find, type, start, code) run only with command-like arguments: `make clean` runs, "make the total round to cents" goes to AshCode. `cls` clears the screen; `"shell_detect": false` in settings turns the guessing off.
- **Shell mode.** Type `!` and press Enter: every line now runs as a command until you type `!` Enter again, type `exit`, or press Esc on an empty line. `/` commands still work inside it. `!command` still runs one command from normal mode.
- **Programs that need the keyboard.** Editors (`vim`, `nano`), `python` or `node` without a script, `ssh`, `gdb`, `less`, `git commit` without `-m` and other interactive programs get the whole window: AshCode steps aside and comes back when they exit. `!!command` does this for any command. AshCode does not see their screen, only that they ran and their exit code.
- **Typing.** `/` opens a menu of commands with descriptions; `@` completes file paths; `↑ ↓` recall earlier prompts. End a line with `\` (or press Alt+Enter) for a new line. A big paste becomes `[Pasted text #1 +40 lines]` in the box and is sent in full.
- **While it works.** Keep typing: Enter queues the message for when the current request finishes. **Esc** interrupts. **Shift+Tab** switches the permission mode (default → accept edits → plan). Ctrl+O shows or hides the model's thinking.
- **Dialogs.** Permission requests are menus: arrows or `1`/`2`/`3`, Enter to confirm, Esc to refuse. Option 3 asks what to do instead. Edits show a numbered, shaded diff.
- **Going back.** Esc Esc (or `/rewind`) lists your earlier messages; pick one, and the conversation returns to just before it with that message back in the box to edit. Files on disk are not changed.
- **Other keys.** `?` on an empty box lists the keys; Ctrl+L clears the screen; Ctrl+C twice or Ctrl+D quits.

**Colours.** Two themes: **dark** is black and red; **light** is white with blue and cyan. The first start asks which one you want; `/theme` changes it (with a live preview), or use `--theme dark|light|auto`. `auto` follows the terminal (and Windows' app theme). `/theme paint on` also sets the terminal's own background to black or white while AshCode runs.

**Commands:** `/help`, `/clear`, `/compact [focus]`, `/context` (what fills the window, as a bar), `/cost`, `/rewind`, `/resume`, `/export [file]` (the conversation as Markdown), `/mode`, `/model`, `/models`, `/think on|off|auto`, `/theme`, `/status`, `/config`, `/init` (writes an `ASH.md` describing your project), `/memory`, `/todos`, `/permissions`, `/watch <cmd>`, `/index`, `/rate good|bad`, `/ai status|start|stop|sense|mini`, `/doctor`, `/exit`.

**Your own commands:** put a Markdown prompt in `.ash/commands/<name>.md` (project) or `~/.ashcode/commands/<name>.md` (yours) and it becomes `/<name>`. `$ARGUMENTS` (or `$1`…`$9`) is replaced by what you type after it; an optional front matter sets `description:` and `argument-hint:`. Subfolders make `/folder:name`. Prompts in `.claude/commands/` are read too.

**Shortcuts:** commands you run are shared with AshCode (so "fix that" works after a failed build); `#note` adds a note to ASH.md; `@file` attaches a file's contents.

`--plain` (or a non-terminal stdin/stdout) uses the simple line-by-line interface instead.

**Project memory:** `ASH.md` in the project root, or `AGENTS.md` / `CLAUDE.md`, plus `~/.ashcode/ASH.md`, is added to the instructions of every session.

### Built for local models

- **Small, stable prompt.** The system prompt plus tool schemas is about 2,400 tokens, compared with 5,000–14,000 for other agent CLIs. It is byte-identical across turns, so colibri's KV-prefix cache only reads what is new. Past reasoning is sent back (`preserve_thinking`) so Qwen3.6's cache keeps matching.
- **Tool calls from imperfect models.** If the server refuses native tools, AshCode falls back to text tool calls (`<tool_call>` blocks). It also salvages calls a model wrote as text, accepts sloppy JSON, maps common tool-name aliases, and stops a model that repeats the same failing call.
- **Context handling.** The context window is read from the server. When it gets close to the limit, AshCode compacts the conversation into a model-written summary (reusing the KV cache); after `context_length_exceeded` it compacts and retries.
- **Responsive.** It streams answers and reasoning, shows a spinner with the elapsed time while the model reads a long prompt, and Esc (or Ctrl+C) interrupts on Windows too.

## Ash-Check: errors explained, fixes checked, code reviewed

Run a build or a program through AshCode and it reads the result like a reviewer would. Two languages so far: C++ (GCC, CMake, make/ninja) and C# (`dotnet build`, `dotnet run`, `dotnet test`, MSBuild); more plug in as "packs".

```
ashcode check -- cmake --build build        a failed build: each root error explained, with a fix
ashcode check -- ./build/shop               a crash: what happened and where
ashcode check --leaks -- ./build/shop       run under Dr. Memory (Windows) or valgrind (Linux)
ashcode check --review --all                review the whole project now
ashcode check --doctor                      which checkers are installed; offers to install the rest
ashcode explain C0201                       the long explanation of an error code
ashcode check -- dotnet test                C#: failing tests and crashes explained
ashcode check -- csc Program.cs             C# without a project (csc or Mono's mcs)
ashcode check --selftest --provider claude  try the model parts with Claude on sample code
```

Inside AshCode, `cmake --build build` or `dotnet build` is checked automatically; `/check`, `/review`, `/fix 2` and `/explain C0201` do the rest.

**C#.** `dotnet build`, `dotnet run` and `dotnet test` get the same treatment, and so do programs compiled with `csc` (Visual Studio's or the Build Tools' compiler; AshCode finds it with vswhere when it is not on PATH, so `csc Program.cs` works outside a Developer Command Prompt) or Mono's `mcs`, run directly or with `mono`: compiler errors (CS…) with plain titles and codes S01xx–S06xx (`ashcode explain S0101`), NuGet and SDK problems, unhandled exceptions and stack overflows pointed at your line (not the framework's), and failing tests with expected and actual values. Fixes (a missing `using`, a typo, a `;`, `async`, `await`) are built on a scratch copy of the project before they are shown, with `dotnet build` or with your own `csc` command; your folder is never touched. (The .NET Framework's own `csc.exe` in C:\Windows only knows C# 5; AshCode says so when that is the one it finds.) After a build that passes, the changed code is reviewed by `rules/csharp.md`: the .NET analyzers' warnings, AshCode's own checks (strings built with `+=` in loops, `List.Contains` in loops, undisposed streams, `.Result`, `async void`, `throw ex;`, `double` for money…), duplicated code, the project's naming (Microsoft's for new projects), and the model's suggestions, whose edits are built first.

**Trying a model before relying on it.** `ashcode check --selftest --provider claude` runs Ash-Check's model parts with Claude on AshCode's own sample code (not yours): the rules check for C++ and C#, a crash and a build error explained, and changed code reviewed in both languages. It shows the estimated cost and asks first (about $0.85 on Claude Opus 5.6, estimated), then saves a report to `~/.ashcode/selftest-*.json`.

- **Errors.** GCC, the linker, CMake, make/ninja and crashing programs (segfaults, Windows access violations, uncaught exceptions, asserts, AddressSanitizer, UBSan, LeakSanitizer, valgrind, Dr. Memory) become one report. Follow-on errors fold into their cause ("3 errors from 1 cause"), template errors point at your line instead of the library's, and common problems get an Ash code (C0101 missing include, C0201 missing `;`, L0402 undefined reference, R0610 leak...) with a plain title, the cause and the fix.
- **Fixes, checked first.** A proposed fix is applied to a scratch copy and compiled with your project's own flags (from `compile_commands.json`) before it is shown as `✓ compiles`. `/fix N` applies it, shows the diff and rebuilds. For link errors AshCode searches the project: "declared in src/cart.h:4, but no .cpp defines it", or "src/tax.cpp is not in add_executable".
- **Review, only when it matters.** After a build that passes, AshCode looks at the code you changed (git diff) and suggests at most 3 things, by the rules files above (`general.md` and `cpp.md`; the header of `cpp.md` sets the order and the number of suggestions): correct → no leaks → minimum overhead → no duplicate code → C++ Core Guidelines → the project's own naming. Naming follows what the project already does (Google style for new projects); exceptions are fine. clang-tidy and cppcheck are used when installed (AshCode offers to install them), plus its own checks: copies in loops and parameters, `reserve`, `std::endl` in loops, raw `new`/`malloc`, duplicated blocks, naming. With a model available (the local AI, or Claude/OpenAI once you agreed to send code there), AshCode first says what the code is for, then proposes better approaches; its edits are compiled before they are shown. Dismiss one with `/check ignore N` and it does not come back.

A project can tune this in `.ash/check.json`, e.g. `{"max_suggestions": 5, "review": "ask"}`. Add `set(CMAKE_EXPORT_COMPILE_COMMANDS ON)` to your CMakeLists.txt so every fix can be verified and clang-tidy can read your flags.

## Settings

`~/.ashcode/settings.json` (user), `.ash/settings.json` (project) and `.ash/settings.local.json` (personal). Environment variables `ASHCODE_PROVIDER`, `ASHCODE_BASE_URL`, `ASHCODE_MODEL`, `ASHCODE_API_KEY`. Main keys:

```json
{
  "provider": "local",
  "providers": {"anthropic": {"model": "claude-opus-5-6"}, "openai": {"model": ""}},
  "servers": {"ollama": {"base_url": "http://localhost:11434/v1", "model": "qwen3-coder"}},
  "effort": "",
  "prices": {"some-model": {"input": 1.0, "output": 4.0}},
  "base_url": "http://127.0.0.1:8000/v1",
  "model": "",
  "permission_mode": "default",
  "permissions": {"allow": ["bash(npm test:*)", "edit_file(src/**)"], "deny": ["bash(rm:*)"]},
  "tool_mode": "auto",
  "thinking": null,
  "theme": "auto",
  "paint_background": false,
  "local_ai": {"memory_profile": "balanced", "kv_slots": 4, "colibri_dir": "", "models_dir": ""},
  "rlm": {"enabled": true, "offload_chars": 12000, "max_iterations": 20, "max_subcalls": 64},
  "sense": {"enabled": true, "base_url": "http://127.0.0.1:8090/v1", "model": "qwen3-embedding-0.6b"},
  "trajectories": {"enabled": false}
}
```

## Layout

```
AshCode.exe  the Windows launcher (source in windows/)
ashcode/   the agent: cli.py (REPL, slash commands), agent.py (loop, compaction), llm.py (streaming
           OpenAI client, tool-call parsing), tools/ (files, shell, search, web, todo, repl,
           semantic), sense.py (code index, watcher), permissions.py, prompts.py, session.py,
           tui.py (the live screen: input box, menus, dialogs), term.py (raw keys, widths),
           theme.py (dark: black and red; light: white, blue, cyan), markdown.py, ui.py (plain UI),
           check/ (Ash-Check: gcc.py parsers, catalog.py error codes, fixes.py checked fixes,
           review.py rules/duplicates/naming, tools.py clang-tidy/cppcheck/valgrind/Dr. Memory, ai.py)
ashai/     the local AI: hardware.py, catalog.py (model choice), memory.py (expert-memory
           profiles, KV slots), colibri.py (install/start/stop, engine patches), sense.py
           (embedding server), patches/ (Ash's colibri patch), cli.py
ashbench/  tasks.py (self-checking coding tasks), cli.py (run, compare)
ashtrain/  data.py, sft.py, mhc.py, latent.py, head.py, cli.py
docs/      ASH_DESIGN.md: the papers, the decisions, what is built
tests/     unittest suite with a scripted OpenAI-compatible streaming server (PyTorch tests skip
           without it)
main.py, AshAssistant.py   the Ash shell
```

Run the tests with `python -m unittest discover -s tests -t .`.

AshAI has also been run against a real colibri checkout: the catalog estimator, `coli serve` started with the lean and balanced memory profiles, AshCode's tool-calling requests accepted by colibri's gateway, auto-start and `stop`. That run used a tiny generated test model, not a downloaded one.

The same holds for the newer work:

- **Ash-Context's parallel sub-calls:** run on a real colibri gateway with 3 KV slots.
- **The hidden-state patch:** run on the real Qwen3.6 engine. colibri's codec tests and its 518 gateway tests pass with the patch.
- **Not verified:** speed and quality on a real model; that is what `ashbench` on your PC is for.
