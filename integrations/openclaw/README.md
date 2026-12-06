# OpenClaw Agent Client Integration for FormGuard AI

FormGuard AI exposes a standard **Model Context Protocol (MCP)** server (`mcp_server/server.py`) over `stdio` transport using the official `mcp` Python SDK (`FastMCP`). OpenClaw (or any compatible MCP agent host) connects as an agent client to invoke **only** safe, permission-checked tools.

## Exposed MCP Tools & Permission Model

| Tool | Access Control | What It Does |
|---|---|---|
| `get_document_requirements` | Read-only scheme rules | Returns allowed formats, size caps, mandatory flags, and required OCR fields. |
| `explain_validation_guidance` | Read-only grounded RAG | Retrieves cited scholarship rules and FAQs explaining why checks fail or warn. |
| `get_application_status` | `MCP_API_TOKEN` + `actor_email` ownership check | Returns workflow status, PASS/WARNING/ERROR counts, and correction checklist. |
| `request_application_validation` | `MCP_API_TOKEN` + `actor_email` ownership check | Executes deterministic validation, stores RAG explanations, and triggers n8n/fallback workflow. |

> **Security & Policy Boundaries:** No tool exposes `password_hash`, raw disk paths, arbitrary SQL execution, or document authenticity claims. Unauthorized `actor_email` or mismatched `MCP_API_TOKEN` calls are rejected and recorded in `audit_logs`.

## Configuring OpenClaw on Windows

1. Ensure `.env` in the project root defines `MCP_API_TOKEN` (matching your OpenClaw client config).
2. Import or merge `integrations/openclaw/openclaw.mcp.json` into your OpenClaw MCP client configuration.
3. Verify the MCP server locally without needing an external OpenClaw installation by running the included stdio MCP client verification script:

```powershell
.\venv\Scripts\python.exe scripts/verify_mcp_stdio.py
```

## Example OpenClaw Agent Workflow

1. **Applicant asks:** *"What documents do I need for State Merit Scholarship 2026?"*  
   -> OpenClaw calls `get_document_requirements(scheme_name="State Merit Scholarship 2026")`.
2. **Applicant asks:** *"Check why application #1 failed pre-submission validation."*  
   -> OpenClaw calls `get_application_status(application_id=1, actor_email="applicant@formguard.local", auth_token=...)`.
3. **Applicant asks:** *"Why does a date mismatch show WARNING instead of rejecting my form?"*  
   -> OpenClaw calls `explain_validation_guidance(query="date mismatch warning manual review")`.
4. **Applicant asks:** *"Re-run validation on my application after I uploaded the marksheet."*  
   -> OpenClaw calls `request_application_validation(application_id=1, actor_email="applicant@formguard.local", auth_token=...)`.
