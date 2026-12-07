"""Safe, permission-checked tool functions exposed by the FormGuard AI MCP server.

Security guarantees:
1. Sensitive tools require a valid shared `MCP_API_TOKEN` (verified via constant-time
   `hmac.compare_digest`) AND a valid `actor_email`.
2. Application access enforces strict ownership (`actor.is_admin or app.applicant_id == actor.id`).
3. Never exposes `password_hash`, raw filesystem paths, or arbitrary SQL/shell access.
4. Every privileged tool invocation is recorded in `audit_logs`.
"""

import hmac
import json

from flask import current_app

from app.extensions import db
from app.models import Application, DocumentRequirement, User, ValidationResult
from app.services.n8n_service import trigger_validation_workflow
from app.services.rag_service import answer_checklist_question, explain_validation_finding
from app.services.validation_service import build_correction_checklist, run_application_validation
from app.utils.decorators import log_audit_event


class MCPPermissionError(PermissionError):
    """Raised when an MCP tool call fails token, user, or ownership checks."""


def verify_mcp_actor(actor_email: str, auth_token: str) -> User:
    """Authenticate MCP caller using shared token and active user lookup."""
    expected_token = (current_app.config.get("MCP_API_TOKEN") or "").strip()
    provided_token = (auth_token or "").strip()
    if not expected_token or not provided_token or not hmac.compare_digest(provided_token, expected_token):
        raise MCPPermissionError("Invalid or missing MCP_API_TOKEN.")

    user = User.query.filter_by(email=(actor_email or "").strip().lower()).first()
    if not user or not user.is_active:
        raise MCPPermissionError("Unknown or inactive actor_email.")
    return user


def _get_authorized_app_for_actor(application_id: int, actor: User) -> Application:
    """Enforce ownership or admin access for MCP application operations."""
    app_record = db.session.get(Application, application_id)
    if not app_record:
        raise ValueError(f"Application #{application_id} not found.")
    if not (actor.is_admin or app_record.applicant_id == actor.id):
        log_audit_event(
            action="MCP_ACCESS_DENIED",
            entity_type="application",
            entity_id=application_id,
            details={"actor_email": actor.email, "reason": "ownership_mismatch"},
            user_id=actor.id,
        )
        raise MCPPermissionError("Access denied: actor does not own this application.")
    return app_record


def tool_get_requirements(scheme_name: str = "State Merit Scholarship 2026") -> dict:
    """Retrieve configured document checklist requirements for a scheme."""
    query = DocumentRequirement.query.filter_by(is_enabled=True)
    if scheme_name.strip():
        query = query.filter_by(scheme_name=scheme_name.strip())
    reqs = query.order_by(DocumentRequirement.is_mandatory.desc(), DocumentRequirement.id.asc()).all()
    return {
        "scheme_name": scheme_name,
        "count": len(reqs),
        "requirements": [
            {
                "document_code": r.document_type.code,
                "document_name": r.document_type.name,
                "is_mandatory": r.is_mandatory,
                "allowed_formats": r.allowed_formats.split(","),
                "max_size_mb": r.max_size_mb,
                "required_fields": json.loads(r.required_fields_json or "[]"),
                "guidance": r.guidance_text,
            }
            for r in reqs
        ],
    }


def tool_get_application_status(application_id: int, actor_email: str, auth_token: str) -> dict:
    """Check application status, validation counts, and correction items with RBAC."""
    actor = verify_mcp_actor(actor_email, auth_token)
    app_record = _get_authorized_app_for_actor(application_id, actor)
    results = ValidationResult.query.filter_by(application_id=app_record.id).order_by(ValidationResult.id.asc()).all()

    log_audit_event(
        action="MCP_GET_STATUS",
        entity_type="application",
        entity_id=app_record.id,
        details={"actor_email": actor.email},
        user_id=actor.id,
    )

    return {
        "application_id": app_record.id,
        "reference_code": app_record.reference_code,
        "scheme_name": app_record.scheme_name,
        "workflow_status": app_record.status,
        "overall_validation_status": app_record.overall_validation_status,
        "counts": {
            "PASS": sum(1 for r in results if r.status == "PASS"),
            "WARNING": sum(1 for r in results if r.status == "WARNING"),
            "ERROR": sum(1 for r in results if r.status == "ERROR"),
        },
        "correction_checklist": build_correction_checklist(results),
        "disclaimer": "Pre-submission completeness/consistency check only; does not verify document authenticity.",
    }


def tool_request_validation(application_id: int, actor_email: str, auth_token: str) -> dict:
    """Run deterministic validation + grounded RAG explanations + n8n dispatch."""
    actor = verify_mcp_actor(actor_email, auth_token)
    app_record = _get_authorized_app_for_actor(application_id, actor)

    summary = run_application_validation(app_record, triggered_by_user_id=actor.id)
    results = ValidationResult.query.filter_by(application_id=app_record.id).order_by(ValidationResult.id.asc()).all()

    ai_provider = current_app.config.get("AI_PROVIDER", "fallback")
    ai_key = current_app.config.get("AI_API_KEY", "")
    ai_model = current_app.config.get("AI_MODEL", "")
    for finding in results:
        if finding.status in ("ERROR", "WARNING"):
            rag_out = explain_validation_finding(finding, app_record.scheme_name, ai_provider, ai_key, ai_model)
            finding.ai_explanation = rag_out["explanation"]
    db.session.commit()

    n8n_result = trigger_validation_workflow(
        app_record,
        summary,
        webhook_url=current_app.config.get("N8N_WEBHOOK_URL"),
        triggered_by_user_id=actor.id,
    )

    log_audit_event(
        action="MCP_VALIDATION_REQUESTED",
        entity_type="application",
        entity_id=app_record.id,
        details={"actor_email": actor.email, "overall_status": summary["overall_status"]},
        user_id=actor.id,
    )

    return {
        "application_id": app_record.id,
        "reference_code": app_record.reference_code,
        "validation": summary,
        "correction_checklist": build_correction_checklist(results),
        "n8n_dispatch": {"mode": n8n_result["mode"], "delivered": n8n_result["delivered"]},
    }


def tool_explain_guidance(query: str, scheme_name: str = "State Merit Scholarship 2026") -> dict:
    """Answer a checklist/validation question using grounded RAG retrieval."""
    return answer_checklist_question(
        question=query,
        scheme_name=scheme_name,
        ai_provider=current_app.config.get("AI_PROVIDER", "fallback"),
        ai_api_key=current_app.config.get("AI_API_KEY", ""),
        ai_model=current_app.config.get("AI_MODEL", ""),
    )
