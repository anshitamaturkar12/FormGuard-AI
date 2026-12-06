"""Standalone stdio MCP client check mimicking OpenClaw connecting to FormGuard AI's MCP server."""

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

PROJECT_ROOT = Path(__file__).resolve().parent.parent


async def main() -> None:
    env = os.environ.copy()
    env.setdefault("MCP_API_TOKEN", "dev-mcp-token-for-verification")
    env.setdefault("APP_ENV", "development")

    server_params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_server.server"],
        cwd=str(PROJECT_ROOT),
        env=env,
    )

    async with stdio_client(server_params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            tools_result = await session.list_tools()
            tool_names = [t.name for t in tools_result.tools]
            print("Discovered MCP Tools:", tool_names)

            req_res = await session.call_tool(
                "get_document_requirements",
                arguments={"scheme_name": "State Merit Scholarship 2026"},
            )
            print("get_document_requirements output:", req_res.content[0].text)

            rag_res = await session.call_tool(
                "explain_validation_guidance",
                arguments={"query": "date mismatch warning manual review"},
            )
            parsed_rag = json.loads(rag_res.content[0].text)
            print("explain_validation_guidance citations:", [c["source_id"] for c in parsed_rag["citations"]])


if __name__ == "__main__":
    asyncio.run(main())
