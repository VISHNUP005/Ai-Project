"""Entry point for Claude Code (.mcp.json): runs the platform's MCP server on stdio. Use the project's venv python."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine.mcp_server import serve  # noqa: E402

serve()
