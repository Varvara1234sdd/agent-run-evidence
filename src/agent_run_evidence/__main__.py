"""Allow running the package via `python -m agent_run_evidence`."""

import sys

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
