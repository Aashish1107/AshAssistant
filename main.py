import os
import shlex
import sys
from pathlib import Path

import AshAssistant as aa

HERE = Path(__file__).resolve().parent

HELP = """
  ash <request>        let the local AI turn a request into a shell command (asks before running)
  ash code [options]   start AshCode, the coding agent, in this folder
  ash setup            install the local AI (colibri + the best open model for this PC)
  ash ai <command>     manage the local AI: status | start | stop | models | doctor
  <anything else>      runs as a normal shell command
  exit                 quit
"""


def interactive_prompt():
    print("Welcome to Ash Shell AI")
    print((HERE / "ash.txt").read_text(encoding="utf-8"))
    print("\nI shall be your AI assistant. How may I assist you today?\n\n    >>> Type 'ash' for help or 'exit' to quit. <<<")

    ash = aa.Ash()

    while True:
        try:
            command = input(">> ")
        except (EOFError, KeyboardInterrupt):
            print("\nExiting the command prompt.")
            break
        stripped = command.strip()
        lowered = stripped.lower()
        if lowered == 'exit':
            print("Exiting the command prompt.")
            break
        if not stripped:
            continue
        if lowered == 'ash':
            print(HELP)
            continue
        words = shlex.split(stripped, posix=os.name != "nt") if lowered.startswith("ash ") else []
        if len(words) >= 2 and words[1] in ("code", "setup", "ai"):
            run_tool(words[1], words[2:])
            continue
        try:
            if 'ash ' in lowered:
                resultCommand = ash.get_command(command)
                print(f"  {resultCommand}")
                if input("  run it? [y/N] ").strip().lower() in ("y", "yes"):
                    os.system(resultCommand)
            else:
                if lowered.startswith("cd "):
                    os.chdir(os.path.expanduser(stripped[3:].strip().strip('"')))
                else:
                    os.system(command)
        except Exception as e:
            print(f"Error: {e}")


def run_tool(name, args):
    """Run AshCode or the local-AI manager in this terminal."""
    try:
        if name == "code":
            from ashcode.cli import main as ashcode_main
            ashcode_main(args)
        else:
            from ashai.cli import main as ashai_main
            ashai_main(["install"] + args if name == "setup" else (args or ["status"]))
    except SystemExit:
        pass
    except KeyboardInterrupt:
        print()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("code", "setup", "ai"):
        run_tool(sys.argv[1], sys.argv[2:])
    else:
        interactive_prompt()
