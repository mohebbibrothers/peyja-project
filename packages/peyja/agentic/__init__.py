"""سرور و قراردادهای استاندارد عامل‌محور (MCP / UCP / Web Bot Auth RFC 9421)."""

from __future__ import annotations

from peyja.agentic.mcp_server import MCP_TOOLS, dispatch_mcp_jsonrpc, verify_web_bot_auth

__all__ = [
    "MCP_TOOLS",
    "dispatch_mcp_jsonrpc",
    "verify_web_bot_auth",
]
