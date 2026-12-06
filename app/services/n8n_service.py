"""n8n workflow automation client with transparent local fallback.

When validation finishes, FormGuard AI triggers an n8n webhook (`N8N_WEBHOOK_URL`)
with structured summary data. If `N8N_WEBHOOK_URL` is not configured or the n8n
instance is unreachable, FormGuard AI honestly records fallback execution rather
than claiming an external workflow succeeded.
"""

import json
from datetime import datetime, timezone

import requests

from app.extensions import db
from app.models import Application, AuditLog, Notification


def trigger_validation_workflow(
    application: Application,
    validation_summary: dict,
    webhook_url: str | None = None,
    triggered_by_user_id: int | None = None,
) -> dict:
    """Dispatch validation completion event to n8n webhook or record local fallback."""
    payload = {
        "event": "validation_completed",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "application_id": application.id,
        "reference_code": application.reference_code,
        "scheme_name": application.scheme_name,
        "applicant_id": application.applicant_id,
        "applicant_name": application.applicant_name_entered,
        "overall_status": validation_summary.get("overall_status"),
        "application_status": validation_summary.get("application_status"),
        "counts": validation_summary.get("counts", {}),
        "checklist_count": validation_summary.get("checklist_count", 0),
    }

    target_url = (webhook_url or "").strip()
    if not target_url:
        db.session.add(
            AuditLog(
                user_id=triggered_by_user_id or application.applicant_id,
                action="N8N_FALLBACK_RECORDED",
                entity_type="application",
                entity_id=str(application.id),
                details_json=json.dumps(
                    {
                        "mode": "local_fallback",
                        "reason": "N8N_WEBHOOK_URL not configured",
                        "overall_status": payload["overall_status"],
                    }
                ),
            )
        )
        db.session.commit()
        return {
            "mode": "local_fallback",
            "delivered": False,
            "reason": "N8N_WEBHOOK_URL is not configured; workflow event logged locally.",
            "payload": payload,
        }

    try:
        resp = requests.post(target_url, json=payload, timeout=4)
        delivered = 200 <= resp.status_code < 300
        action_name = "N8N_WEBHOOK_DELIVERED" if delivered else "N8N_WEBHOOK_ERROR"
        db.session.add(
            AuditLog(
                user_id=triggered_by_user_id or application.applicant_id,
                action=action_name,
                entity_type="application",
                entity_id=str(application.id),
                details_json=json.dumps(
                    {
                        "mode": "n8n_webhook",
                        "status_code": resp.status_code,
                        "delivered": delivered,
                    }
                ),
            )
        )
        if not delivered:
            db.session.add(
                Notification(
                    user_id=application.applicant_id,
                    application_id=application.id,
                    title=f"Workflow Dispatch Notice: {application.reference_code}",
                    message=f"n8n webhook returned HTTP {resp.status_code}; validation status remains saved locally.",
                    channel="in_app",
                )
            )
        db.session.commit()
        return {
            "mode": "n8n_webhook",
            "delivered": delivered,
            "status_code": resp.status_code,
            "payload": payload,
        }
    except requests.RequestException as exc:
        db.session.add(
            AuditLog(
                user_id=triggered_by_user_id or application.applicant_id,
                action="N8N_WEBHOOK_UNREACHABLE",
                entity_type="application",
                entity_id=str(application.id),
                details_json=json.dumps(
                    {
                        "mode": "local_fallback_after_error",
                        "error": str(exc),
                    }
                ),
            )
        )
        db.session.commit()
        return {
            "mode": "local_fallback_after_error",
            "delivered": False,
            "reason": f"n8n webhook unreachable: {exc}",
            "payload": payload,
        }
