"""Claude Code UserPromptSubmit hook entry point. Run with the project's venv python; always exits 0 (fails open)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    from engine.hook import run
    sys.exit(run())
except SystemExit:
    raise
except BaseException:
    sys.exit(0)
