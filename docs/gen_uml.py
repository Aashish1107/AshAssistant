"""Generates docs/uml.html, the UML views of Ash (static inline SVG, no runtime script).

Run it after a design change: python docs/gen_uml.py
"""
from html import escape as E

from pathlib import Path
OUT = Path(__file__).with_name("uml.html")
LH = 15          # member line height
PAD = 8


def esc(s):
    return E(str(s), quote=True)


class Svg:
    def __init__(self, w, h, label):
        self.w, self.h, self.label, self.parts = w, h, label, []

    def add(self, s):
        self.parts.append(s)

    def render(self):
        defs = """<defs>
<marker id="{p}open" viewBox="0 0 12 12" refX="11" refY="6" markerWidth="12" markerHeight="12" orient="auto-start-reverse" markerUnits="userSpaceOnUse"><path d="M1 1 L11 6 L1 11" fill="none" stroke="currentColor" stroke-width="1.4"/></marker>
<marker id="{p}tri" viewBox="0 0 16 16" refX="15" refY="8" markerWidth="16" markerHeight="16" orient="auto-start-reverse" markerUnits="userSpaceOnUse"><path d="M1 1 L15 8 L1 15 Z" class="mbg" stroke="currentColor" stroke-width="1.4"/></marker>
<marker id="{p}dia" viewBox="0 0 20 12" refX="19" refY="6" markerWidth="20" markerHeight="12" orient="auto-start-reverse" markerUnits="userSpaceOnUse"><path d="M1 6 L10 1 L19 6 L10 11 Z" fill="currentColor" stroke="currentColor"/></marker>
<marker id="{p}odia" viewBox="0 0 20 12" refX="19" refY="6" markerWidth="20" markerHeight="12" orient="auto-start-reverse" markerUnits="userSpaceOnUse"><path d="M1 6 L10 1 L19 6 L10 11 Z" class="mbg" stroke="currentColor" stroke-width="1.2"/></marker>
<marker id="{p}fill" viewBox="0 0 12 12" refX="11" refY="6" markerWidth="12" markerHeight="12" orient="auto-start-reverse" markerUnits="userSpaceOnUse"><path d="M1 1 L11 6 L1 11 Z" fill="currentColor"/></marker>
</defs>""".replace("{p}", self.pid)
        return (f'<svg viewBox="0 0 {self.w} {self.h}" role="img" aria-label="{esc(self.label)}" '
                f'xmlns="http://www.w3.org/2000/svg">{defs}{"".join(self.parts)}</svg>')

    pid = "m"


def text(x, y, s, size=12, anchor="start", weight=400, cls="", italic=False):
    st = ' font-style="italic"' if italic else ""
    c = f' class="{cls}"' if cls else ""
    return (f'<text x="{x}" y="{y}" font-size="{size}" text-anchor="{anchor}" font-weight="{weight}"{st}{c}>'
            f'{esc(s)}</text>')


def path(pts, kind="assoc", label=None, lpos=None, anchor="middle", pid="m"):
    d = "M" + " L".join(f"{x} {y}" for x, y in pts)
    dash = ' stroke-dasharray="6 4"' if kind in ("dep", "ret") else ""
    start = end = ""
    if kind in ("assoc", "dep"):
        end = f' marker-end="url(#{pid}open)"'
    elif kind == "inherit":
        end = f' marker-end="url(#{pid}tri)"'
    elif kind == "compose":
        start = f' marker-start="url(#{pid}dia)"'
        end = f' marker-end="url(#{pid}open)"'
    elif kind == "aggregate":
        start = f' marker-start="url(#{pid}odia)"'
        end = f' marker-end="url(#{pid}open)"'
    elif kind == "msg":
        end = f' marker-end="url(#{pid}fill)"'
    elif kind == "ret":
        end = f' marker-end="url(#{pid}open)"'
    s = f'<path d="{d}" fill="none" stroke="currentColor" stroke-width="1.3"{dash}{start}{end}/>'
    if label:
        lx, ly = lpos if lpos else ((pts[0][0] + pts[-1][0]) / 2, (pts[0][1] + pts[-1][1]) / 2 - 6)
        s += text(lx, ly, label, 11.5, anchor, cls="lbl")
    return s


# --------------------------------------------------------------------------
# shapes
# --------------------------------------------------------------------------

def class_box(svg, x, y, w, name, attrs=(), methods=(), color="blue", stereo=None, note=None):
    head = 22 + (14 if stereo else 0)
    h = head + PAD + LH * max(1, len(attrs)) + PAD + LH * max(1, len(methods)) + PAD
    s = f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="3" class="box {color}"/>'
    s += f'<rect x="{x}" y="{y}" width="{w}" height="{head}" rx="3" class="head {color}"/>'
    ty = y + 15
    if stereo:
        s += text(x + w / 2, ty, f"«{stereo}»", 11, "middle", cls="lbl")
        ty += 14
    s += text(x + w / 2, ty + 1, name, 13.5, "middle", 700, italic=(stereo == "abstract"))
    yy = y + head
    s += f'<line x1="{x}" y1="{yy}" x2="{x + w}" y2="{yy}" class="ln {color}"/>'
    yy += PAD + 11
    for a in attrs or ["—"]:
        s += text(x + 8, yy, a, 11.5, cls="mem")
        yy += LH
    yy += PAD - 11
    s += f'<line x1="{x}" y1="{yy}" x2="{x + w}" y2="{yy}" class="ln {color}"/>'
    yy += PAD + 11
    for m in methods or ["—"]:
        s += text(x + 8, yy, m, 11.5, cls="mem")
        yy += LH
    svg.add(s)
    return h


def comp(svg, x, y, w, h, title, lines=(), color="blue", stereo="process", size=12):
    s = f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="4" class="box {color}"/>'
    # UML component icon
    ix, iy = x + w - 26, y + 9
    s += (f'<rect x="{ix}" y="{iy}" width="16" height="18" class="icon {color}"/>'
          f'<rect x="{ix - 4}" y="{iy + 3}" width="8" height="4" class="icon {color}"/>'
          f'<rect x="{ix - 4}" y="{iy + 11}" width="8" height="4" class="icon {color}"/>')
    s += text(x + 12, y + 18, f"«{stereo}»", 11, cls="lbl")
    s += text(x + 12, y + 35, title, 14, weight=700)
    yy = y + 54
    for l in lines:
        s += text(x + 12, yy, l, size, cls="mem")
        yy += size + 4
    svg.add(s)


def node(svg, x, y, w, h, title, lines=(), color="ink", stereo="device", depth=10):
    s = (f'<path d="M{x} {y} L{x + depth} {y - depth} L{x + w + depth} {y - depth} L{x + w + depth} {y + h - depth} '
         f'L{x + w} {y + h} L{x + w} {y} Z" class="nodeside {color}"/>')
    s += f'<rect x="{x}" y="{y}" width="{w}" height="{h}" class="nodebox {color}"/>'
    s += f'<path d="M{x + w} {y} L{x + w + depth} {y - depth}" class="ln {color}"/>'
    s += text(x + 12, y + 18, f"«{stereo}»", 11, cls="lbl")
    s += text(x + 12, y + 35, title, 14, weight=700)
    yy = y + 53
    for l in lines:
        s += text(x + 12, yy, l, 12, cls="mem")
        yy += 16
    svg.add(s)


def package(svg, x, y, w, h, name, lines=(), color="blue", nested=None):
    s = f'<rect x="{x}" y="{y}" width="{min(120, w * 0.42)}" height="18" class="box {color}"/>'
    s += f'<rect x="{x}" y="{y + 18}" width="{w}" height="{h}" class="box {color}"/>'
    s += text(x + 10, y + 13.5, name, 12.5, weight=700)
    yy = y + 40
    for l in lines:
        s += text(x + 12, yy, l, 12, cls="mem")
        yy += 17
    if nested:
        nx, ny = x + 12, yy - 4
        nw, nh = w - 24, 18 + 10 + 17 * len(nested[1])
        s += f'<rect x="{nx}" y="{ny}" width="80" height="15" class="head {color}"/>'
        s += f'<rect x="{nx}" y="{ny + 15}" width="{nw}" height="{nh}" class="head {color}"/>'
        s += text(nx + 8, ny + 11.5, nested[0], 11, weight=700)
        y2 = ny + 34
        for l in nested[1]:
            s += text(nx + 10, y2, l, 11.5, cls="mem")
            y2 += 17
    svg.add(s)


# ==========================================================================
# 1. deployment
# ==========================================================================

def deployment():
    s = Svg(1200, 650, "Deployment: what runs on the PC and how the parts talk")
    s.pid = "d"
    node(s, 20, 44, 1150, 590, "Your PC · Windows 11 · 64 GB RAM · 8 GB NVIDIA · 250 GB for Ash", (), "ink",
         "device", 12)
    # AshCode process with the REPL worker nested
    comp(s, 50, 100, 330, 300, "AshCode  (ashcode)", [
        "App: REPL, slash commands, -p mode",
        "Agent: loop, compaction, KV-slot pinning",
        "Tools: read · write · edit · bash · glob",
        "  grep · search_code · list_dir · web_fetch",
        "  todo_write · python",
        "Permissions · Session · Config · UI",
    ], "blue")
    comp(s, 70, 290, 290, 92, "REPL worker", ["llm_query · llm_batch · chunks", "out_1, out_2 … (large outputs)"],
         "blue", "child process", 11.5)
    # servers
    comp(s, 470, 100, 330, 80, "Ash-Sense  llama-server :8090", ["Qwen3-Embedding-0.6B · CPU only"], "green")
    comp(s, 470, 200, 330, 190, "Ash-Core  colibri :8000", [
        "gateway: openai_server.py + Ash patch",
        "  (x_colibri_hidden: last | mean)",
        "engine: qwen36 · experts streamed",
        "model: Qwen3.6-35B-A3B",
        "KV slots: 0 = conversation, 1–3 spare",
    ], "red")
    comp(s, 470, 410, 330, 104, "Ash-mini  colibri :8001", ["Qwen3-4B Q4_K_M (fine-tuned by ashtrain)",
                                                            "4 KV slots · 3 GB of VRAM"], "red")
    # devices and files
    node(s, 890, 100, 270, 86, "GPU · 8 GB", ["Ash-mini: 3 GB", "Ash-Core: hot experts, the rest"], "ink")
    node(s, 890, 212, 270, 70, "RAM · 64 GB", ["dense part + expert cache"], "ink")
    node(s, 890, 308, 270, 70, "SSD", ["models; cold experts streamed"], "ink")
    comp(s, 890, 402, 270, 168, "~/.ashcode", [
        "settings.json · sessions/",
        "trajectories/*.jsonl (+ .subcalls)",
        "bench/ reports · train/runs",
        "colibri/ + patches · mini/ · sense/",
    ], "ink", "artifact", 11.5)
    # tools that drive the rest
    comp(s, 50, 430, 150, 96, "ashbench", ["run · collect", "ashtrain: sft · export"], "amber", "process", 11.5)
    comp(s, 230, 430, 150, 96, "ashai", ["install · start · stop", "mini · sense"], "red", "process", 11.5)
    # flows
    s.add(path([(380, 140), (470, 140)], "assoc", "/v1/embeddings", (425, 132), pid="d"))
    s.add(path([(380, 250), (470, 250)], "assoc", "chat · slot 0", (425, 242), pid="d"))
    s.add(path([(360, 345), (430, 345), (430, 462), (470, 462)], "assoc", "llm_batch ×N", (424, 420), "end", pid="d"))
    s.add(path([(800, 215), (845, 215), (845, 143), (890, 143)], "assoc", "hot experts", (840, 196), "end", pid="d"))
    s.add(path([(800, 247), (890, 247)], "assoc", "dense+cache", (845, 240), pid="d"))
    s.add(path([(800, 343), (890, 343)], "assoc", "streams", (845, 336), pid="d"))
    s.add(path([(125, 430), (125, 400)], "dep", pid="d"))
    s.add(text(133, 420, "runs ashcode -p", 11.5, cls="lbl"))
    s.add(path([(305, 526), (305, 578), (635, 578), (635, 514)], "dep", "spawns · stops · coli import", (470, 572), pid="d"))
    s.add(path([(125, 526), (125, 604), (1025, 604), (1025, 570)], "dep", "trajectories · GGUF · reports", (575, 598), pid="d"))
    return s.render()


# ==========================================================================
# 2. packages
# ==========================================================================

def packages():
    s = Svg(1200, 470, "Packages and their dependencies")
    s.pid = "p"
    package(s, 40, 60, 330, 320, "ashcode", [
        "cli · agent · llm · config · permissions",
        "prompts · session · sense · tui · theme · ui",
    ], "blue", ("tools", ["base · files · shell · search · semantic", "repl (+ _repl_worker) · web · todo"]))
    package(s, 440, 60, 320, 180, "ashai", ["cli · colibri · catalog · hardware", "memory · mini · sense"], "red",
            ("patches", ["0001-qwen36-hidden-states.patch"]))
    package(s, 440, 300, 320, 110, "external", ["colibri: C engines + gateway", "llama.cpp: llama-server, converter",
                                                "PyTorch · transformers · peft"], "ink")
    package(s, 830, 60, 330, 120, "ashbench", ["cli: run · collect · compare", "tasks · generator (7 families)"],
            "amber")
    package(s, 830, 240, 330, 170, "ashtrain", ["cli · pipeline · data · sft", "mhc · latent · head · export"],
            "amber")
    s.add(path([(370, 150), (440, 150)], "dep", "«use»", (405, 143), pid="p"))
    s.add(text(405, 168, "starts servers", 11, "middle", cls="lbl"))
    s.add(path([(600, 258), (600, 300)], "dep", "«use» drives coli", (606, 284), "start", pid="p"))
    s.add(path([(995, 60), (995, 30), (205, 30), (205, 78)], "dep", "«use» runs ashcode -p", (600, 24), pid="p"))
    s.add(path([(830, 300), (795, 300), (795, 200), (760, 200)], "dep", "«use» Mini", (802, 231), "start", pid="p"))
    s.add(path([(830, 370), (760, 370)], "dep", "«use»", (795, 363), pid="p"))
    s.add(path([(995, 428), (995, 452), (205, 452), (205, 398)], "dep", "«use» ChatClient · Embedder (decision head)",
               (600, 446), pid="p"))
    return s.render()


# ==========================================================================
# 3. classes: AshCode
# ==========================================================================

def classes_agent():
    s = Svg(1200, 930, "Class diagram of AshCode, the agent")
    s.pid = "c"
    C = [30, 330, 630, 930]
    W = 240
    yA = 30
    hApp = class_box(s, C[0], yA, W, "App", ["config: Config", "client: ChatClient", "session: Session",
                                             "pending_notes: list"],
                     ["connect(): bool", "send(text): str", "slash(line): bool", "watch(command)",
                      "record_trajectory()", "rate(verdict)"], "blue")
    hAg = class_box(s, C[1], yA, W, "Agent", ["messages: list", "tool_mode: native | text", "root_slot: int?",
                                              "subcall_log: str?", "ui: UI"],
                    ["run(text): str", "setup_rlm()", "subcall_target(info, slots)", "compact(focus): bool",
                     "estimate_tokens(): int"], "blue")
    hCC = class_box(s, C[2], yA, W, "ChatClient", ["base_url: str", "model: str"],
                    ["chat(msgs, tools, options): AssistantTurn", "server_info(): dict", "hidden_state(msgs, pooling)",
                     "context_length(): int", "list_models()"], "blue")
    hAT = class_box(s, C[3], yA, W, "AssistantTurn", ["content · reasoning", "finish_reason · usage"],
                    ["to_message(): dict"], "blue")
    yB = yA + max(hApp, hAg, hCC) + 60
    hCfg = class_box(s, C[0], yB, W, "Config", ["data: dict", "project_root: Path"],
                     ["get(key)", "add_allow_rule(rule)"], "blue")
    hPerm = class_box(s, C[1], yB, W, "Permissions", ["mode: default | accept-edits", "   | plan | yolo",
                                                      "allow · deny: rules"],
                      ["decide(tool, args, ctx)", "remember(tool, args)"], "blue")
    hReg = class_box(s, C[2], yB, W, "ToolRegistry", ["tools: dict[str, Tool]", "aliases: dict"],
                     ["get(name): Tool", "schemas(): list"], "blue")
    hTC = class_box(s, C[3], yB, W, "ToolCall", ["id · name", "arguments: JSON text"],
                    ["parsed_arguments(): dict"], "blue")
    yC = yB + max(hCfg, hPerm, hReg, hTC) + 60
    hSes = class_box(s, C[0], yC, W, "Session", ["id: str", "folder: Path"], ["save(messages, meta)",
                                                                              "list() · load(id)"], "blue")
    hCtx = class_box(s, C[1], yC, W, "ToolContext", ["cwd · project_root", "read_files: dict", "repl: PythonREPL?",
                                                     "code_index: CodeIndex?"],
                     ["resolve(path)", "check_fresh(path)"], "blue")
    hTool = class_box(s, C[2], yC, W, "Tool", ["name: str", "kind: read | edit | exec", "   | network"],
                      ["schema(): dict", "preview(args, ctx)", "run(args, ctx): ToolResult"], "blue", "abstract")
    hUI = class_box(s, C[3], yC, W, "UI", ["spinner: Spinner", "show_thinking: bool"],
                    ["on_event(kind, data)", "tool_call() · tool_result()", "ask_permission(): answer",
                     "QuietUI: -p and tests"], "blue")
    yD = yC + max(hSes, hCtx, hTool, hUI) + 60
    hRepl = class_box(s, C[0], yD, W, "PythonREPL", ["proc: worker process", "config: slots, budgets"],
                      ["run(code, timeout): dict", "store(value): name", "reset_budget()"], "blue")
    hIdx = class_box(s, C[1], yD, W, "CodeIndex", ["files: chunks + vectors", "cache: .ash/index"],
                     ["refresh(): stats", "search(query, k): hits"], "green")
    # tool subclasses strip
    subs = ["ReadFile", "WriteFile", "EditFile", "Bash", "Glob", "Grep", "ListDir", "WebFetch", "TodoWrite",
            "SearchCode", "Python"]
    sx, sy, bw, bh, gap = C[2], yD + 20, 82, 30, 9.6
    cols = 6
    tops = []
    for i, n in enumerate(subs):
        r, c = divmod(i, cols)
        x = sx + c * (bw + gap)
        y = sy + r * (bh + 26)
        s.add(f'<rect x="{x}" y="{y}" width="{bw}" height="{bh}" rx="3" class="box blue"/>')
        s.add(text(x + bw / 2, y + 19, n, 12, "middle", 600))
        tops.append((x + bw / 2, y))
    yE = yD + max(hRepl, hIdx) + 60
    hEmb = class_box(s, C[1], yE, W, "Embedder", ["base_url · dims: 256"], ["embed(texts) · embed_query(q)"],
                     "green")
    hW = class_box(s, C[0], yE, W, "Watcher", ["z: 3.0 · mean · dists"], ["judge(window): reason?",
                                                                         "run(command, on_wake)"], "green")
    # relationships
    mid = lambda y, h: y + h / 2
    s.add(path([(C[0] + W, yA + 60), (C[1], yA + 60)], "compose", "1", (C[1] - 12, yA + 54), pid="c"))
    s.add(path([(C[1] + W, yA + 60), (C[2], yA + 60)], "assoc", pid="c"))
    s.add(path([(C[2] + W, yA + 40), (C[3], yA + 40)], "dep", "«creates»", (C[2] + W + 30, yA + 33), pid="c"))
    s.add(path([(C[3] + W / 2, yA + hAT), (C[3] + W / 2, yB)], "compose", "0..*", (C[3] + W / 2 + 8, yB - 8),
               "start", pid="c"))
    s.add(path([(C[1] + W / 2, yA + hAg), (C[1] + W / 2, yB)], "assoc", pid="c"))
    s.add(path([(C[1] + W - 30, yA + hAg), (C[1] + W - 30, yB - 25), (C[2] + 40, yB - 25), (C[2] + 40, yB)],
               "assoc", pid="c"))
    s.add(path([(C[1], yA + hAg - 20), (C[1] - 22, yA + hAg - 20), (C[1] - 22, yC + 30), (C[1], yC + 30)],
               "assoc", pid="c"))
    s.add(path([(C[0], yA + 40), (C[0] - 15, yA + 40), (C[0] - 15, yB + 30), (C[0], yB + 30)], "assoc", pid="c"))
    s.add(path([(C[0] + 30, yA + hApp), (C[0] + 30, yA + hApp + 20), (C[0] - 8, yA + hApp + 20),
                (C[0] - 8, yC + 30), (C[0], yC + 30)], "assoc", pid="c"))
    s.add(path([(C[2] + W / 2, yB + hReg), (C[2] + W / 2, yC)], "aggregate", "1..*", (C[2] + W / 2 + 8, yC - 8),
               "start", pid="c"))
    s.add(path([(C[1] + 40, yC + hCtx), (C[1] + 40, yD)], "aggregate", "0..1", (C[1] + 48, yD - 8), "start",
               pid="c"))
    s.add(path([(C[1], yC + hCtx - 20), (C[0] + W + 30, yC + hCtx - 20), (C[0] + W + 30, yD + 30),
                (C[0] + W, yD + 30)], "aggregate", "0..1", (C[0] + W + 4, yD + 22), "start", pid="c"))
    s.add(path([(C[1] + W / 2, yD + hIdx), (C[1] + W / 2, yE)], "assoc", "0..1", (C[1] + W / 2 + 8, yE - 8),
               "start", pid="c"))
    s.add(path([(C[0] + W, yE + 30), (C[1], yE + 30)], "assoc", pid="c"))
    # inheritance tree
    bus = yD + 6
    ln = lambda d: s.add(f'<path d="{d}" stroke="currentColor" stroke-width="1.3" fill="none"/>')
    row2 = sy + bh + 26
    gapx = sx + 3 * (bw + gap) - gap / 2          # between the 3rd and 4th box of row 1
    ln(f"M{tops[0][0]} {bus} L{tops[5][0]} {bus}")
    ln(f"M{tops[6][0]} {row2 - 10} L{tops[-1][0]} {row2 - 10}")
    ln(f"M{tops[6][0]} {row2 - 10} L{gapx} {row2 - 10} L{gapx} {bus}")
    for (x, y) in tops:
        ln(f"M{x} {y} L{x} {bus if y == sy else row2 - 10}")
    s.add(path([(C[2] + W / 2, bus), (C[2] + W / 2, yC + hTool)], "inherit", pid="c"))
    s.add(text(sx, row2 + bh + 22, "Python uses PythonREPL · SearchCode uses CodeIndex", 11.5, cls="lbl"))
    s.h = yE + max(hEmb, hW) + 30
    return s.render()


# ==========================================================================
# 4. classes: local AI and training
# ==========================================================================

def classes_ai():
    s = Svg(1200, 900, "Class diagram of AshAI, ashbench and ashtrain")
    s.pid = "a"
    C = [30, 330, 630, 930]
    W = 240
    s.add(text(30, 22, "AshAI — the local servers", 13, weight=700, cls="lbl"))
    yA = 34
    hCol = class_box(s, C[0], yA, W, "Colibri", ["root: checkout path"],
                     ["ensure_checkout(update)", "apply_patches() · revert_patches()", "install(model_id)",
                      "start(plan) · stop()", "serve_command(plan)", "wait_ready(url)"], "red")
    hPlan = class_box(s, C[1], yA, W, "MemoryPlan", ["profile: lean | balanced | speed", "args: --kv-slots, --vram",
                                                     "env: PIN, CAP_RAISE, PIPE"],
                      ["describe(): str", "build_plan(profile, hw, …)"], "red")
    hHw = class_box(s, C[2], yA, W, "Hardware", ["ram_total_gb · disk_free_gb", "gpus: GPU[*]"],
                    ["best_vram_gb", "detect(models_dir)"], "red")
    hCand = class_box(s, C[3], yA, W, "Candidate", ["model_id · rank · tok_s", "tier · fits"],
                      ["catalog.pick(cands, profile)"], "red")
    yB = yA + max(hCol, hPlan, hHw, hCand) + 50
    hMini = class_box(s, C[0], yB, W, "Mini", ["port: 8001 · vram_gb: 3", "settings: model_dir"],
                      ["download_base(repo, quant)", "use(gguf): model dir", "start() · stop()"], "red")
    hSense = class_box(s, C[1], yB, W, "Sense", ["model: qwen3-embedding-0.6b", "port: 8090"],
                       ["install() · start()", "query_prefix()"], "green")
    s.add(path([(C[0] + W, yA + 70), (C[1], yA + 70)], "dep", "«uses»", (C[0] + W + 30, yA + 63), pid="a"))
    s.add(path([(C[1] + W, yA + 50), (C[2], yA + 50)], "dep", "«reads»", (C[1] + W + 30, yA + 43), pid="a"))
    s.add(path([(C[3], yA + 50), (C[2] + W, yA + 50)], "dep", "«reads»", (C[2] + W + 30, yA + 43), pid="a"))
    s.add(path([(C[0] + W / 2, yB), (C[0] + W / 2, yA + hCol)], "assoc", "runs coli", (C[0] + W / 2 + 8, yB - 16),
               "start", pid="a"))
    # training band
    yT = yB + max(hMini, hSense) + 46
    s.add(f'<line x1="20" y1="{yT - 24}" x2="1180" y2="{yT - 24}" class="sep"/>')
    s.add(text(30, yT - 6, "ashbench and ashtrain — measuring and training", 13, weight=700, cls="lbl"))
    yT += 8
    hTask = class_box(s, C[0], yT, W, "Task", ["id · kind · prompt", "timeout"],
                      ["setup(folder)", "check(folder, answer)", "solve(folder): answer"], "amber")
    hPipe = class_box(s, C[1], yT, W, "Pipeline", ["state: pipeline.json", "steps: preflight … after"],
                      ["run(): int", "collect() · data() · sft()", "export() · after()"], "amber")
    hCfg = class_box(s, C[2], yT, W, "SFTConfig", ["model · data · steps: ≤300", "batch: 64 · load_4bit",
                                                   "mhc: bool"],
                     ["sft.train(cfg): report", "compare_mhc(cfg)"], "amber")
    hFS = class_box(s, C[3], yT, W, "FilterStats", ["kept · samples", "dropped_failed · _long · _broken"],
                    ["build_sft() · build_subcall_sft()"], "amber")
    yU = yT + max(hTask, hPipe, hCfg, hFS) + 50
    hMHC = class_box(s, C[1], yU, W, "MHCCoefficients", ["phi: nC × (n²+2n)", "alpha · b_pre · b_post · b_res"],
                     ["forward(streams): pre, post, res", "retrofit_mhc(model, n=4)"], "amber", "nn.Module")
    hLink = class_box(s, C[2], yU, W, "RecursiveLink", ["w1 · w2 (w2 starts at 0)"],
                      ["forward(h) = h + W2·GELU(W1·h)", "train_link(model, m=80)"], "amber", "nn.Module")
    hHead = class_box(s, C[3], yU, W, "DecisionHead", ["labels · weight", "label_embeddings · scale"],
                      ["predict(hidden): label, probs", "train_head(): InfoNCE"], "amber")
    hGen = class_box(s, C[0], yU, W, "generator", ["FAMILIES: bugfix · feature", "rename · config · logs",
                                                   "lookup · aggregate"], ["generate(count, seed): Task[*]"],
                     "amber", "module")
    s.add(path([(C[0] + W / 2, yU), (C[0] + W / 2, yT + hTask)], "dep", "«creates»", (C[0] + W / 2 + 8, yU - 14),
               "start", pid="a"))
    s.add(path([(C[1], yT + 40), (C[0] + W, yT + 40)], "dep", "«runs»", (C[0] + W + 30, yT + 33), pid="a"))
    s.add(path([(C[1] + W, yT + 40), (C[2], yT + 40)], "dep", "«trains»", (C[1] + W + 30, yT + 33), pid="a"))
    s.add(path([(C[2] + W, yT + 60), (C[3], yT + 60)], "dep", "«filters»", (C[2] + W + 30, yT + 53), pid="a"))
    s.add(path([(C[1] + 40, yT), (C[1] + 40, yB + hSense + 14), (C[0] + W + 25, yB + hSense + 14),
                (C[0] + W + 25, yB + 40), (C[0] + W, yB + 40)], "dep", "«deploys»", (C[0] + W + 30, yB + hSense + 8),
               "start", pid="a"))
    s.add(path([(C[2] + W / 2, yT + hCfg), (C[2] + W / 2, yU)], "dep", "«uses» if mhc", (C[2] + W / 2 + 8, yU - 14),
               "start", pid="a"))
    s.add(path([(C[2] + 40, yT + hCfg), (C[2] + 40, yU - 22), (C[1] + W / 2, yU - 22), (C[1] + W / 2, yU)],
               "dep", pid="a"))
    s.h = yU + max(hMHC, hLink, hHead, hGen) + 30
    return s.render()


# ==========================================================================
# 5. sequence
# ==========================================================================

def sequence():
    lanes = [("User", 75, "ink"), ("App", 205, "blue"), ("Agent", 345, "blue"), ("ChatClient", 495, "blue"),
             ("Ash-Core :8000", 660, "red"), ("REPL worker", 835, "blue"), ("Ash-mini :8001", 1060, "red")]
    X = {n: x for n, x, _ in lanes}
    s = Svg(1200, 820, "Sequence: one request with a large output and parallel sub-calls")
    s.pid = "s"
    top, bottom = 30, 800
    for n, x, col in lanes:
        s.add(f'<rect x="{x - 62}" y="{top}" width="124" height="32" rx="3" class="box {col}"/>')
        s.add(text(x, top + 21, n, 12.5, "middle", 700))
        s.add(f'<line x1="{x}" y1="{top + 32}" x2="{x}" y2="{bottom}" class="life"/>')
    y = [90]

    def msg(a, b, label, kind="msg", dy=32):
        ya = y[0]
        if a == b:
            x = X[a]
            s.add(path([(x, ya), (x + 40, ya), (x + 40, ya + 16), (x + 3, ya + 16)], kind, pid="s"))
            s.add(text(x + 48, ya + 12, label, 11.5, cls="lbl"))
            y[0] += dy + 10
            return
        xa, xb = X[a], X[b]
        xb2 = xb - 3 if xb > xa else xb + 3
        s.add(path([(xa, ya), (xb2, ya)], kind, pid="s"))
        s.add(text((xa + xb) / 2, ya - 6, label, 11.5, "middle", cls="lbl"))
        y[0] += dy

    msg("User", "App", "“fix the failing tests”")
    msg("App", "Agent", "run(text)")
    msg("Agent", "ChatClient", "chat(messages, tools, cache_slot=0)")
    msg("ChatClient", "Ash-Core :8000", "POST /v1/chat/completions · SSE")
    msg("Ash-Core :8000", "Agent", "tool_call bash(\"pytest\")", "ret")
    msg("Agent", "Agent", "Permissions.decide → ask → run bash")
    msg("Agent", "REPL worker", "store(60 KB of output) → out_1", dy=34)
    msg("Agent", "ChatClient", "chat(… a 2 KB preview of out_1 …)")
    msg("ChatClient", "Ash-Core :8000", "POST · prefix read from cache")
    msg("Ash-Core :8000", "Agent", "tool_call python(llm_batch(chunks(out_1)))", "ret")
    msg("Agent", "REPL worker", "run(code)", dy=40)
    fy = y[0] - 22
    for i in range(3):
        msg("REPL worker", "Ash-mini :8001", f"POST · cache_slot {i}", dy=26)
    s.add(f'<rect x="{X["REPL worker"] - 70}" y="{fy}" width="{X["Ash-mini :8001"] - X["REPL worker"] + 140}" '
          f'height="{y[0] - fy - 6}" class="frag"/>')
    s.add(text(X["REPL worker"] - 64, fy + 13, "par", 11.5, weight=700))
    y[0] += 8
    msg("Ash-mini :8001", "REPL worker", "3 answers (decoded together)", "ret")
    msg("REPL worker", "Agent", "printed findings", "ret")
    msg("Agent", "Ash-Core :8000", "chat(… findings …) via ChatClient")
    msg("Ash-Core :8000", "Agent", "final answer", "ret")
    msg("Agent", "App", "answer", "ret")
    msg("App", "App", "Session.save · record_trajectory")
    msg("App", "User", "streamed answer", "ret")
    s.h = y[0] + 10
    out = s.render()
    return out.replace(f'y2="{bottom}"', f'y2="{y[0] - 10}"')


# ==========================================================================
# 6. activity: the training pipeline
# ==========================================================================

def activity():
    s = Svg(1200, 470, "Activity: the local training loop, ashtrain pipeline")
    s.pid = "t"

    def act(x, y, w, title, sub, color):
        s.add(f'<rect x="{x}" y="{y}" width="{w}" height="58" rx="18" class="box {color}"/>')
        s.add(text(x + w / 2, y + 25, title, 13, "middle", 700))
        s.add(text(x + w / 2, y + 43, sub, 11, "middle", cls="lbl"))

    def diamond(x, y, label, below=True):
        s.add(f'<path d="M{x} {y - 18} L{x + 18} {y} L{x} {y + 18} L{x - 18} {y} Z" class="box ink"/>')
        s.add(text(x, y + (36 if below else -26), label, 11.5, "middle", cls="lbl"))

    y1, y2 = 90, 330
    s.add(f'<circle cx="40" cy="{y1 + 29}" r="9" fill="currentColor"/>')
    act(80, y1, 130, "preflight", "CUDA · colibri · Ash-mini", "amber")
    act(250, y1, 130, "baseline", "ashbench run", "amber")
    # collect loop as an expansion region
    s.add(f'<rect x="420" y="{y1 - 34}" width="380" height="130" rx="10" class="frag"/>')
    s.add(text(430, y1 - 18, "collect · for each generated task", 11.5, weight=700))
    act(440, y1, 110, "attempt", "ashcode -p", "blue")
    act(590, y1, 90, "check", "task.check", "amber")
    diamond(730, y1 + 29, "passed?", True)
    s.add(path([(730, y1 + 47), (730, y1 + 80), (495, y1 + 80), (495, y1 + 58)], "assoc", "no, tries left",
               (612, y1 + 74), pid="t"))
    s.add(text(432, y1 + 112, "sub-calls answered by Ash-Core (the teacher)", 11, cls="lbl"))
    act(850, y1, 140, "data", "RLM filter · sub-call set", "amber")
    diamond(1060, y1 + 29, "≥ 100 samples?", True)
    s.add(path([(1060, y1 + 11), (1060, y1 - 50), (610, y1 - 50), (610, y1 - 34)], "assoc", "no: collect more",
               (835, y1 - 56), pid="t"))
    # row 2
    act(80, y2, 150, "sft", "QLoRA · Qwen3-4B", "amber")
    act(270, y2, 170, "export", "merge → GGUF → Q4_K_M", "amber")
    act(480, y2, 160, "deploy", "coli import · restart mini", "red")
    act(680, y2, 140, "after", "ashbench run", "amber")
    diamond(880, y2 + 29, "better?", True)
    act(950, y2 - 80, 150, "keep Ash-mini", "keep collecting", "red")
    act(950, y2 + 80, 150, "ashai mini off", "sub-calls → Ash-Core", "red")
    for (xa, xb, yy) in [(49, 80, y1 + 29), (210, 250, y1 + 29), (380, 440, y1 + 29), (550, 590, y1 + 29),
                         (680, 712, y1 + 29), (990, 1042, y1 + 29), (230, 270, y2 + 29), (440, 480, y2 + 29),
                         (640, 680, y2 + 29), (820, 862, y2 + 29)]:
        s.add(path([(xa, yy), (xb, yy)], "assoc", pid="t"))
    s.add(path([(748, y1 + 29), (850, y1 + 29)], "assoc", "yes", (799, y1 + 22), pid="t"))
    s.add(path([(1078, y1 + 29), (1150, y1 + 29), (1150, y1 + 165), (155, y1 + 165), (155, y2)], "assoc", "yes",
               (1158, y1 + 100), "start", pid="t"))
    s.add(path([(880, y2 + 11), (880, y2 - 51), (950, y2 - 51)], "assoc", "yes", (886, y2 - 58), "start", pid="t"))
    s.add(path([(880, y2 + 47), (880, y2 + 109), (950, y2 + 109)], "assoc", "no", (886, y2 + 102), "start", pid="t"))
    for yy in (y2 - 51, y2 + 109):
        s.add(f'<circle cx="1140" cy="{yy}" r="10" class="mbg" stroke="currentColor" stroke-width="1.4"/>'
              f'<circle cx="1140" cy="{yy}" r="5.5" fill="currentColor"/>')
        s.add(path([(1100, yy), (1128, yy)], "assoc", pid="t"))
    s.add(text(80, y2 + 92, "Every finished step is saved in ~/.ashcode/train/pipeline.json:", 11.5, cls="lbl"))
    s.add(text(80, y2 + 108, "running the same command again resumes; --from STEP reruns from a step.", 11.5,
               cls="lbl"))
    return s.render()


PAPERS = [
    ("Recursive Language Models (2512.24601)", "Ash-Context: python REPL, out_N variables, llm_batch on KV slots; "
     "ashbench collect; Ash-mini as the sub-call model", "real colibri: 3 slots decoded together; tiny Ash-mini answered llm_batch"),
    ("SAR (2111.06483)", "lean memory profile (fixed expert slots + prefetch); one KV slot per conversation",
     "existing colibri knobs; SSD-tiered KV skipped by decision"),
    ("VL-JEPA (2512.10942)", "Ash-Sense: search_code, /watch; colibri patch x_colibri_hidden; DecisionHead",
     "patch: real Qwen3.6 engine + 518 gateway tests; head on synthetic data"),
    ("mHC (2512.24880)", "MHCCoefficients retrofit and ashtrain mhc-compare", "tiny Qwen3: base within 1e-5 at start, mixing learns"),
    ("RecursiveMAS (2604.25917)", "RecursiveLink, ashtrain think (Ash-Think)", "tiny Qwen3: loss falls, model frozen"),
]


def page():
    figs = [
        ("deployment", "Deployment", "What runs on your PC",
         deployment(), "Four processes and one child process. AshCode talks to Ash-Core on KV slot 0; the python "
         "tool's worker sends sub-calls to Ash-mini; search uses Ash-Sense on the CPU. ashbench, ashtrain and ashai "
         "only start, measure and train. Dashed arrows are control and files, solid arrows are requests."),
        ("packages", "Packages", "Five packages, stdlib-only except ashtrain",
         packages(), "AshCode depends on AshAI only to start the servers it needs. ashbench drives AshCode as a "
         "user would (ashcode -p in a throwaway folder). ashtrain alone needs PyTorch. tests/ (67 tests) covers all "
         "of them against a scripted OpenAI-compatible server."),
        ("agent", "Classes · AshCode", "The agent: one loop, tools behind one interface",
         classes_agent(), "App owns an Agent, which streams turns through ChatClient and runs the tools the model "
         "calls, each through Permissions. ToolContext carries what tools share: the working directory, the read "
         "files, the Python REPL and the code index."),
        ("ai", "Classes · AshAI, ashbench, ashtrain", "The servers, the tasks and the training",
         classes_ai(), "Colibri starts servers with a MemoryPlan built from the Hardware; Mini is a second colibri "
         "server. The Pipeline runs generated Tasks, filters what passed, trains with SFTConfig and deploys through Mini. "
         "MHCCoefficients, RecursiveLink and DecisionHead are the experiments."),
        ("sequence", "Sequence", "One request: a big output, then parallel sub-calls",
         sequence(), "The 60 KB test output never enters the prompt: AshCode stores it as out_1 and sends a preview. "
         "The model then asks the REPL to analyse it in chunks, which Ash-mini answers in parallel on its own KV "
         "slots, so the conversation keeps slot 0 and its cached prefix on Ash-Core."),
        ("training", "Activity", "The local training loop",
         activity(), "ashtrain pipeline: Ash collects its own passing runs, Ash-mini learns Ash-Core's sub-call "
         "answers from them, and the result is kept only if the benchmark does not get worse."),
    ]
    nav = "".join(f'<a href="#{i}">{esc(t)}</a>' for i, t, *_ in figs)
    body = ""
    for i, t, h, svg, cap in figs:
        body += (f'<section id="{i}"><h2>{esc(h)}</h2><figure><div class="scroll fig">{svg}</div>'
                 f'<figcaption>{esc(cap)}</figcaption></figure></section>')
    rows = "".join(f"<tr><td>{esc(a)}</td><td>{esc(b)}</td><td>{esc(c)}</td></tr>" for a, b, c in PAPERS)
    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Ash UML design</title>
<meta name="claude:search" content="UML design of the Ash local AI coding system as built: a deployment diagram of the processes on a Windows PC, a package diagram, two class diagrams, a sequence diagram of one agent request and an activity diagram of the local training loop. Line drawings on white with colour-coded subsystems. Also called an architecture diagram or system design.">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Figtree:wght@400;600;700;800&display=swap" rel="stylesheet">
<style>
:root{{color-scheme:light dark;--bg:light-dark(#ffffff,#0e1116);--ink:light-dark(#111418,#e9ecef);--mute:light-dark(#4b5563,#a5adb8);
--blue:light-dark(#0a5cff,#5b93ff);--red:light-dark(#e6261f,#ff6a5f);--amber:light-dark(#d99a00,#ffc43d);--green:light-dark(#00a05a,#35c47f);--line:light-dark(#d7dbe0,#2b313a)}}
:root[data-theme=light]{{color-scheme:light}}:root[data-theme=dark]{{color-scheme:dark}}
*{{box-sizing:border-box;min-width:0}}
body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 Figtree,system-ui,sans-serif;overflow-x:clip}}
header{{background:var(--blue);color:#fff;padding:28px 16px 0}}
header .in,main{{max-width:1240px;margin:0 auto}}
h1{{font-size:clamp(32px,5vw,50px);line-height:1.05;margin:0 0 10px;font-weight:800}}
header p{{margin:0 0 18px;max-width:68ch;font-size:17px}}
.legend{{display:flex;flex-wrap:wrap;gap:8px 18px;padding:12px 0 16px;font-size:14px}}
.legend span::before{{content:"";display:inline-block;width:14px;height:14px;border-radius:3px;margin-right:7px;vertical-align:-2px;background:var(--c);border:2px solid #fff}}
nav.scroll{{display:flex;gap:6px;overflow-x:auto;padding:0 0 14px;white-space:nowrap}}
nav a{{color:#fff;text-decoration:none;border:1.5px solid rgba(255,255,255,.7);border-radius:999px;padding:7px 14px;font-size:14px;font-weight:600;min-height:36px;display:inline-flex;align-items:center}}
nav a:hover,nav a:focus-visible{{background:#fff;color:var(--blue);outline:none}}
main{{padding:8px 16px 48px}}
section{{padding-top:22px}}
h2{{font-size:26px;line-height:1.15;margin:16px 0 10px;font-weight:800}}
figure{{margin:0}}
.fig{{overflow-x:auto;border:1px solid var(--line);border-radius:8px;padding:10px;background:var(--bg)}}
.fig svg{{display:block;width:100%;min-width:1080px;height:auto;color:var(--ink);font-family:Figtree,system-ui,sans-serif}}
figcaption{{color:var(--mute);margin-top:10px;max-width:80ch;font-size:15.5px}}
svg .box{{stroke-width:1.5}}
svg .box.blue{{fill:color-mix(in srgb,var(--blue) 7%,var(--bg));stroke:var(--blue)}}
svg .box.red{{fill:color-mix(in srgb,var(--red) 7%,var(--bg));stroke:var(--red)}}
svg .box.amber{{fill:color-mix(in srgb,var(--amber) 12%,var(--bg));stroke:var(--amber)}}
svg .box.green{{fill:color-mix(in srgb,var(--green) 8%,var(--bg));stroke:var(--green)}}
svg .box.ink{{fill:var(--bg);stroke:var(--ink)}}
svg .head.blue{{fill:color-mix(in srgb,var(--blue) 16%,var(--bg));stroke:var(--blue)}}
svg .head.red{{fill:color-mix(in srgb,var(--red) 16%,var(--bg));stroke:var(--red)}}
svg .head.amber{{fill:color-mix(in srgb,var(--amber) 26%,var(--bg));stroke:var(--amber)}}
svg .head.green{{fill:color-mix(in srgb,var(--green) 18%,var(--bg));stroke:var(--green)}}
svg .head.ink{{fill:color-mix(in srgb,var(--ink) 6%,var(--bg));stroke:var(--ink)}}
svg .ln.blue{{stroke:var(--blue)}}svg .ln.red{{stroke:var(--red)}}svg .ln.amber{{stroke:var(--amber)}}svg .ln.green{{stroke:var(--green)}}svg .ln.ink{{stroke:var(--ink)}}
svg .icon{{fill:var(--bg);stroke-width:1.2}}svg .icon.blue{{stroke:var(--blue)}}svg .icon.red{{stroke:var(--red)}}svg .icon.green{{stroke:var(--green)}}svg .icon.amber{{stroke:var(--amber)}}svg .icon.ink{{stroke:var(--ink)}}
svg .nodebox{{fill:none;stroke:var(--ink);stroke-width:1.5}}svg .nodeside{{fill:color-mix(in srgb,var(--ink) 5%,var(--bg));stroke:var(--ink);stroke-width:1.5}}
svg text{{fill:currentColor}}svg .lbl{{fill:var(--mute)}}svg .mem{{fill:currentColor}}
svg .mbg{{fill:var(--bg)}}svg .life{{stroke:var(--mute);stroke-dasharray:4 4}}
svg .frag{{fill:none;stroke:var(--mute);stroke-width:1.2;stroke-dasharray:2 3}}svg .sep{{stroke:var(--line);stroke-width:1.5}}
table{{width:100%;border-collapse:collapse;font-size:15px;margin-top:6px}}
th,td{{text-align:start;vertical-align:top;padding:10px 12px;border-bottom:1px solid var(--line)}}
th{{font-weight:700}}td:first-child{{font-weight:600;white-space:nowrap}}
.note{{color:var(--mute);font-size:14px;margin-top:14px}}
@media(max-width:600px){{table{{font-size:13px}}.stack thead{{display:none}}.stack tr{{display:grid;padding-block:10px}}.stack td{{display:flow-root;border:0;padding:3px 0;padding-inline-start:8em;text-align:start;white-space:normal}}.stack td::before{{content:attr(data-l);float:inline-start;width:7.5em;margin-inline-start:-8em;font-weight:600}}}}
</style></head><body>
<header><div class="in">
<h1>Ash, as built</h1>
<p>Six UML views of the code on branch ccr-0913562b-76x9ts (30 Dec 2026): AshCode, the agent; AshAI and its colibri servers; Ash-Sense; Ash-mini; ashbench; and ashtrain.</p>
<div class="legend"><span style="--c:#0a5cff">AshCode, the agent</span><span style="--c:#e6261f">AshAI and the colibri servers</span><span style="--c:#00a05a">Ash-Sense, embeddings</span><span style="--c:#ffb400">ashbench and ashtrain</span></div>
<nav class="scroll">{nav}<a href="#papers">Papers</a></nav>
</div></header>
<main>
{body}
<section id="papers"><h2>Where each paper lives in the code</h2>
<table class="stack"><thead><tr><th>Paper</th><th>Built as</th><th>Checked</th></tr></thead><tbody>{rows}</tbody></table>
<p class="note">Checked means run in the development sandbox, with tiny generated models; nothing is measured on the real models or your PC yet.</p>
</section>
</main>
<script>new MutationObserver(()=>{{for(const c of document.querySelectorAll('.stack td:not([data-l])')){{let i=0,p=c;while(p=p.previousElementSibling)i+=p.colSpan;c.dataset.l=c.closest('table').rows[0].cells[i]?.textContent||''}}}}).observe(document,{{childList:true,subtree:true}})</script>
</body></html>"""
    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write(html)
    print("wrote", OUT, len(html))


if __name__ == "__main__":
    page()
