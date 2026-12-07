"""Lightweight session-backed CSRF protection for HTML form submissions."""

import hmac
import secrets

from flask import abort, current_app, request, session


def get_csrf_token() -> str:
    """Return the active session's CSRF token, creating one if needed."""
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def validate_csrf_on_request() -> None:
    """Validate CSRF token on non-API state-changing form requests when enabled."""
    if not current_app.config.get("WTF_CSRF_ENABLED", True):
        return
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return
    if request.path.startswith("/api/"):
        return

    session_token = session.get("_csrf_token")
    submitted_token = request.form.get("csrf_token") or request.headers.get("X-CSRFToken")
    if not session_token or not submitted_token or not hmac.compare_digest(session_token, submitted_token):
        abort(400, description="Invalid or missing CSRF token. Refresh the page and try again.")
