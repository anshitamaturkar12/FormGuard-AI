"""Phase 5 tests: Grounded RAG retrieval, n8n workflow & fallback, MCP permission checks, and OpenClaw config."""

import json
from pathlib import Path

from app.extensions import db
from app.models import Application, AuditLog, Notification, User
from app.services import n8n_service
from app.services.mcp_tools import (
    MCPPermissionError,
    tool_explain_guidance,
    tool_get_application_status,
    tool_get_requirements,
    tool_request_validation,
)
from app.services.rag_service import answer_checklist_question, retrieve_relevant_passages
from mcp_server.server import mcp as mcp_server


def _api_login(client, email: str, password: str):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def test_rag_retrieval_citations_and_assistant_api(client, app):
    """RAG assistant must retrieve relevant rules with source IDs and never fabricate values."""
    with app.app_context():
        passages = retrieve_relevant_passages("Missing required document Marksheet", scheme_name="State Merit Scholarship 2026")
        assert len(passages) >= 1
        source_ids = {p["source_id"] for p in passages}
        assert "RULE-DOC-MARK-01" in source_ids or any(s.startswith("DB-REQ-") for s in source_ids)

        qa = answer_checklist_question("Why is uncertain OCR not auto-rejected?")
        assert qa["mode"] == "deterministic_rag_fallback"
        assert any(c["source_id"] == "RULE-OCR-01" for c in qa["citations"])

    assert _api_login(client, "applicant@formguard.local", "Applicant@12345").status_code == 200
    resp = client.post(
        "/api/v1/assistant/ask",
        json={"question": "What formats are allowed for Passport Photograph?"},
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["mode"] == "deterministic_rag_fallback"
    assert len(data["citations"]) >= 1

    status_resp = client.get("/api/v1/integrations/status")
    assert status_resp.status_code == 200
    assert status_resp.get_json()["n8n"]["active_mode"] == "local_fallback"


def test_n8n_workflow_dispatch_fallback_webhook_and_callback(client, app, monkeypatch):
    """Verify n8n local fallback when unconfigured, mocked webhook delivery, and authenticated callback."""
    app.config["MCP_API_TOKEN"] = "test-n8n-secret"
    assert _api_login(client, "applicant@formguard.local", "Applicant@12345").status_code == 200

    with app.app_context():
        seeded_app = Application.query.filter_by(reference_code="FG-2026-0001").first()
        app_id = seeded_app.id

    # 1. Validation without N8N_WEBHOOK_URL -> local fallback recorded cleanly
    val_res = client.post(f"/api/v1/applications/{app_id}/validate")
    assert val_res.status_code == 200
    val_json = val_res.get_json()
    assert val_json["validation"]["n8n_dispatch"]["mode"] == "local_fallback"
    assert val_json["validation"]["n8n_dispatch"]["delivered"] is False
    # Check that ERROR/WARNING findings received grounded ai_explanation
    error_items = [r for r in val_json["results"] if r["status"] == "ERROR"]
    assert error_items and error_items[0]["ai_explanation"]

    with app.app_context():
        assert AuditLog.query.filter_by(action="N8N_FALLBACK_RECORDED").count() == 1

    # 2. Validation with configured N8N_WEBHOOK_URL -> HTTP POST dispatched
    captured = {}

    class _FakeResp:
        status_code = 200

    def _fake_post(url, json=None, timeout=None):
        captured["url"] = url
        captured["payload"] = json
        return _FakeResp()

    monkeypatch.setattr(n8n_service.requests, "post", _fake_post)
    app.config["N8N_WEBHOOK_URL"] = "http://localhost:5678/webhook/formguard-validation-complete"

    val_res2 = client.post(f"/api/v1/applications/{app_id}/validate")
    assert val_res2.status_code == 200
    assert val_res2.get_json()["validation"]["n8n_dispatch"]["delivered"] is True
    assert captured["payload"]["event"] == "validation_completed"
    assert captured["payload"]["reference_code"] == "FG-2026-0001"

    # 3. Inbound n8n callback rejects invalid token and accepts valid token
    bad_cb = client.post(
        "/api/v1/integrations/n8n/callback",
        headers={"X-FormGuard-Token": "wrong-token"},
        json={"application_id": app_id, "title": "Test", "message": "Test"},
    )
    assert bad_cb.status_code == 401

    good_cb = client.post(
        "/api/v1/integrations/n8n/callback",
        headers={"X-FormGuard-Token": "test-n8n-secret"},
        json={
            "application_id": app_id,
            "title": "n8n Workflow Recorded",
            "message": "Notification sent via n8n.",
            "workflow_execution_id": "exec-99",
        },
    )
    assert good_cb.status_code == 201
    with app.app_context():
        n8n_notif = Notification.query.filter_by(channel="n8n_webhook", application_id=app_id).first()
        assert n8n_notif is not None
        assert n8n_notif.title == "n8n Workflow Recorded"


def test_mcp_controlled_tools_permissions_and_openclaw_artifacts(app):
    """MCP tools must enforce token + ownership permissions and expose only safe tools."""
    app.config["MCP_API_TOKEN"] = "mcp-secret-123"

    # Verify MCPServer registered the exact 4 controlled tools
    tool_names = set(mcp_server._tool_manager._tools.keys())
    assert tool_names == {
        "get_document_requirements",
        "get_application_status",
        "request_application_validation",
        "explain_validation_guidance",
    }

    # Verify OpenClaw config & n8n workflow JSON are valid JSON
    openclaw_cfg = json.loads(Path("integrations/openclaw/openclaw.mcp.json").read_text(encoding="utf-8"))
    assert "formguard-ai" in openclaw_cfg["mcpServers"]
    n8n_wf = json.loads(Path("integrations/n8n/formguard_validation_workflow.json").read_text(encoding="utf-8"))
    assert len(n8n_wf["nodes"]) >= 4

    with app.app_context():
        other = User(full_name="Other User", email="other@example.com", role="applicant")
        other.set_password("OtherPass@123")
        db.session.add(other)
        db.session.commit()

        seeded_app = Application.query.filter_by(reference_code="FG-2026-0001").first()
        app_id = seeded_app.id

        # Read-only tools work safely
        reqs = tool_get_requirements("State Merit Scholarship 2026")
        assert reqs["count"] == 4
        guidance = tool_explain_guidance("income certificate date")
        assert len(guidance["citations"]) >= 1

        # Reject bad token
        try:
            tool_get_application_status(app_id, "applicant@formguard.local", "wrong-token")
            assert False, "Expected MCPPermissionError for invalid token"
        except MCPPermissionError:
            pass

        # Reject another applicant trying to read/validate someone else's application
        try:
            tool_get_application_status(app_id, "other@example.com", "mcp-secret-123")
            assert False, "Expected MCPPermissionError for ownership mismatch"
        except MCPPermissionError:
            pass

        # Allow owner to read status and request validation
        status_out = tool_get_application_status(app_id, "applicant@formguard.local", "mcp-secret-123")
        assert status_out["reference_code"] == "FG-2026-0001"

        val_out = tool_request_validation(app_id, "applicant@formguard.local", "mcp-secret-123")
        assert val_out["validation"]["overall_status"] == "ERROR"
        assert AuditLog.query.filter_by(action="MCP_VALIDATION_REQUESTED").count() == 1
