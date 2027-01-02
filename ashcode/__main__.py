import sys

if sys.version_info < (3, 9):
    print(f"AshCode needs Python 3.9 or newer; this is Python {sys.version.split()[0]}.")
    raise SystemExit(1)

from ashcode.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
