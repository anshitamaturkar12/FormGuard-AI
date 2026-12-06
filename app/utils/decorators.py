"""Role-based access control decorators, audit helper, and URL safety checks."""

import json
from functools import wraps
from urllib.parse import urljoin, urlparse

from flask import abort, has_request_context, jsonify, request
from flask_login import current_user

from app.extensions import db
from app.models import AuditLog


def is_safe_redirect_url(target: str | None) -> bool:
    """Prevent open-redirect vulnerabilities by ensuring target stays on same host."""
    if not target:
        return False
    ref_url = urlparse(request.host_url)
    test_url = urlparse(urljoin(request.host_url, target))
    return test_url.scheme in ("http", "https") and ref_url.netloc == test_url.netloc


def roles_required(*roles: str):
    """Restrict access to authenticated users holding one of the given roles."""

    def decorator(view_func):
        @wraps(view_func)
        def wrapped_view(*args, **kwargs):
            if not current_user.is_authenticated:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Authentication required"}), 401
                abort(401)

            if current_user.role not in roles:
                log_audit_event(
                    action="ACCESS_DENIED",
                    entity_type="route",
                    entity_id=request.path,
                    details={"required_roles": list(roles), "user_role": current_user.role},
                    user_id=current_user.id,
                )
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Insufficient permissions for this resource"}), 403
                abort(403)

            return view_func(*args, **kwargs)

        return wrapped_view

    return decorator


def admin_required(view_func):
    """Shortcut decorator restricting a route to admin users."""
    return roles_required("admin")(view_func)


def applicant_required(view_func):
    """Shortcut decorator restricting a route to applicant users."""
    return roles_required("applicant")(view_func)


def log_audit_event(
    action: str,
    entity_type: str,
    entity_id: str | int | None = None,
    details: dict | None = None,
    user_id: int | None = None,
) -> None:
    """Record an auditable event in the `audit_logs` table."""
    resolved_user_id = user_id
    ip_address = "cli-or-mcp"
    if has_request_context():
        if resolved_user_id is None and current_user and current_user.is_authenticated:
            resolved_user_id = current_user.id
        ip_address = request.headers.get("X-Forwarded-For", request.remote_addr)
        if ip_address and "," in ip_address:
            ip_address = ip_address.split(",")[0].strip()

    entry = AuditLog(
        user_id=resolved_user_id,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        details_json=json.dumps(details) if details is not None else None,
        ip_address=ip_address,
    )
    db.session.add(entry)
    db.session.commit()
