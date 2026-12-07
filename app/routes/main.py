"""Core web views and role-aware dashboard entry points."""

from flask import Blueprint, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import text

from app.extensions import db
from app.models import (
    Application,
    AuditLog,
    DocumentRequirement,
    DocumentType,
    Notification,
    UploadedDocument,
    User,
)
from app.utils.decorators import admin_required, applicant_required

main_bp = Blueprint("main", __name__)


@main_bp.route("/")
def index():
    """Render public landing page explaining FormGuard AI."""
    return render_template("index.html")


@main_bp.route("/dashboard")
@login_required
def dashboard():
    """Route authenticated users to their role-specific dashboard."""
    if current_user.is_admin:
        return redirect(url_for("main.admin_dashboard"))
    return redirect(url_for("main.applicant_dashboard"))


@main_bp.route("/applicant/dashboard")
@login_required
@applicant_required
def applicant_dashboard():
    """Applicant dashboard showing KPIs, upload progress, missing docs, notifications, and activity."""
    applications = (
        Application.query.filter_by(applicant_id=current_user.id)
        .order_by(Application.created_at.desc())
        .all()
    )
    requirements = (
        DocumentRequirement.query.filter_by(is_enabled=True)
        .order_by(DocumentRequirement.is_mandatory.desc(), DocumentRequirement.id.asc())
        .all()
    )
    notifications = (
        Notification.query.filter_by(user_id=current_user.id)
        .order_by(Notification.created_at.desc())
        .limit(5)
        .all()
    )
    recent_activity = (
        AuditLog.query.filter_by(user_id=current_user.id)
        .order_by(AuditLog.created_at.desc())
        .limit(6)
        .all()
    )

    reqs_by_scheme: dict[str, list[DocumentRequirement]] = {}
    for req in requirements:
        reqs_by_scheme.setdefault(req.scheme_name, []).append(req)

    app_cards: list[dict] = []
    for app_item in applications:
        scheme_reqs = reqs_by_scheme.get(app_item.scheme_name, [])
        mandatory_reqs = [r for r in scheme_reqs if r.is_mandatory]
        uploaded_type_ids = {d.document_type_id for d in app_item.uploaded_documents.all()}
        missing_docs = [r.document_type.name for r in mandatory_reqs if r.document_type_id not in uploaded_type_ids]
        uploaded_mandatory = len(mandatory_reqs) - len(missing_docs)
        progress_pct = int((uploaded_mandatory / len(mandatory_reqs)) * 100) if mandatory_reqs else 100
        app_cards.append(
            {
                "app": app_item,
                "uploaded_mandatory": uploaded_mandatory,
                "total_mandatory": len(mandatory_reqs),
                "progress_pct": progress_pct,
                "missing_docs": missing_docs,
            }
        )

    total_docs = (
        UploadedDocument.query.join(Application)
        .filter(Application.applicant_id == current_user.id)
        .count()
    )
    stats = {
        "total": len(applications),
        "pending": sum(1 for a in applications if a.overall_validation_status == "PENDING"),
        "needs_correction": sum(1 for a in applications if a.overall_validation_status in ("WARNING", "ERROR")),
        "ready": sum(1 for a in applications if a.overall_validation_status == "PASS"),
        "uploaded_docs": total_docs,
    }
    return render_template(
        "applicant/dashboard.html",
        applications=applications,
        app_cards=app_cards,
        requirements=requirements,
        notifications=notifications,
        recent_activity=recent_activity,
        stats=stats,
    )


@main_bp.route("/admin/dashboard")
@login_required
@admin_required
def admin_dashboard():
    """Admin dashboard displaying platform KPIs, filterable applications, and recent activity."""
    status_filter = request.args.get("status", "").strip()
    search_q = request.args.get("q", "").strip()

    app_query = Application.query
    if status_filter:
        app_query = app_query.filter(Application.overall_validation_status == status_filter)
    if search_q:
        like_pat = f"%{search_q}%"
        app_query = app_query.filter(
            db.or_(
                Application.reference_code.ilike(like_pat),
                Application.applicant_name_entered.ilike(like_pat),
                Application.scheme_name.ilike(like_pat),
            )
        )

    applications = app_query.order_by(Application.created_at.desc()).limit(25).all()
    stats = {
        "total_applicants": User.query.filter_by(role="applicant").count(),
        "total_applications": Application.query.count(),
        "pending_apps": Application.query.filter_by(overall_validation_status="PENDING").count(),
        "error_apps": Application.query.filter(
            Application.overall_validation_status.in_(["ERROR", "WARNING"])
        ).count(),
        "passed_apps": Application.query.filter_by(overall_validation_status="PASS").count(),
        "document_types": DocumentType.query.count(),
        "requirements": DocumentRequirement.query.count(),
    }
    recent_audits = AuditLog.query.order_by(AuditLog.created_at.desc()).limit(10).all()
    return render_template(
        "admin/dashboard.html",
        stats=stats,
        recent_applications=applications,
        recent_audits=recent_audits,
        status_filter=status_filter,
        search_q=search_q,
    )


@main_bp.route("/health")
def health_check():
    """Verify Flask server and database connectivity."""
    try:
        db.session.execute(text("SELECT 1"))
        db_dialect = db.engine.dialect.name
        return jsonify({"status": "ok", "database": "connected", "dialect": db_dialect}), 200
    except Exception as exc:
        return jsonify({"status": "error", "database": "disconnected", "detail": str(exc)}), 500
