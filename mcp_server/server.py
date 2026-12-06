"""FormGuard AI MCP Server (stdio transport via official MCP Python SDK).

Exposes strictly scoped, permission-checked tools for OpenClaw and other MCP clients:
1. get_document_requirements
2. get_application_status
3. request_application_validation
4. explain_validation_guidance

Run locally:
    python -m mcp_server.server
"""

import json

from mcp.server.mcpserver import MCPServer

from app import create_app
from app.services.mcp_tools import (
    MCPPermissionError,
    tool_explain_guidance,
    tool_get_application_status,
    tool_get_requirements,
    tool_request_validation,
)

mcp = MCPServer("formguard-ai")
_flask_app = create_app()


@mcp.tool()
def get_document_requirements(scheme_name: str = "State Merit Scholarship 2026") -> str:
    """Retrieve admin-configured document checklist requirements for a scholarship scheme."""
    with _flask_app.app_context():
        result = tool_get_requirements(scheme_name=scheme_name)
        return json.dumps(result, indent=2)


@mcp.tool()
def get_application_status(application_id: int, actor_email: str, auth_token: str) -> str:
    """Check application validation status and correction checklist (requires valid MCP token & ownership)."""
    with _flask_app.app_context():
        try:
            result = tool_get_application_status(
                application_id=application_id,
                actor_email=actor_email,
                auth_token=auth_token,
            )
            return json.dumps(result, indent=2)
        except (MCPPermissionError, ValueError) as exc:
            return json.dumps({"error": str(exc)}, indent=2)


@mcp.tool()
def request_application_validation(application_id: int, actor_email: str, auth_token: str) -> str:
    """Trigger deterministic pre-submission validation + RAG explanations (requires valid MCP token & ownership)."""
    with _flask_app.app_context():
        try:
            result = tool_request_validation(
                application_id=application_id,
                actor_email=actor_email,
                auth_token=auth_token,
            )
            return json.dumps(result, indent=2)
        except (MCPPermissionError, ValueError) as exc:
            return json.dumps({"error": str(exc)}, indent=2)


@mcp.tool()
def explain_validation_guidance(query: str, scheme_name: str = "State Merit Scholarship 2026") -> str:
    """Retrieve grounded scholarship checklist rules and FAQs explaining validation requirements."""
    with _flask_app.app_context():
        result = tool_explain_guidance(query=query, scheme_name=scheme_name)
        return json.dumps(result, indent=2)


if __name__ == "__main__":
    mcp.run(transport="stdio")
