"""Administrator routes: checklist/requirement management, audit logs, and status review."""

import json

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import login_required

from app.extensions import db
from app.models import Application, AuditLog, DocumentRequirement, DocumentType, Notification
from app.utils.decorators import admin_required, log_audit_event

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")

ALLOWED_APP_STATUSES = {"draft", "submitted", "under_review", "needs_correction", "ready_for_submission"}
VALID_FILE_FORMATS = {"pdf", "jpg", "jpeg", "png"}


def _normalize_formats(raw_formats: str) -> tuple[str, list[str]]:
    """Validate and normalize comma-separated file extensions."""
    parts = [p.strip().lower().lstrip(".") for p in raw_formats.split(",") if p.strip()]
    invalid = [p for p in parts if p not in VALID_FILE_FORMATS]
    if not parts:
        return "", ["At least one allowed format (pdf, jpg, jpeg, png) must be specified."]
    if invalid:
        return "", [f"Unsupported file format(s): {', '.join(invalid)}. Allowed: pdf, jpg, jpeg, png."]
    # Preserve order while deduplicating
    unique = list(dict.fromkeys(parts))
    return ",".join(unique), []


def _parse_required_fields(raw_fields: str) -> str:
    """Accept either JSON array or comma-separated field names and store as JSON array."""
    cleaned = (raw_fields or "").strip()
    if not cleaned:
        return "[]"
    if cleaned.startswith("["):
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, list):
                return json.dumps([str(item).strip() for item in parsed if str(item).strip()])
        except json.JSONDecodeError:
            pass
    items = [part.strip() for part in cleaned.split(",") if part.strip()]
    return json.dumps(items)


@admin_bp.route("/requirements", methods=["GET", "POST"])
@login_required
@admin_required
def manage_requirements():
    """View and add configurable scheme document requirements."""
    if request.method == "POST":
        scheme_name = request.form.get("scheme_name", "").strip()
        doc_type_id_raw = request.form.get("document_type_id", "")
        is_mandatory = bool(request.form.get("is_mandatory"))
        raw_formats = request.form.get("allowed_formats", "pdf,jpg,jpeg,png")
        max_size_raw = request.form.get("max_size_mb", "5")
        required_fields_raw = request.form.get("required_fields", "")
        guidance_text = request.form.get("guidance_text", "").strip() or None

        errors: list[str] = []
        if len(scheme_name) < 3:
            errors.append("Scheme name must be at least 3 characters.")
        if not doc_type_id_raw.isdigit() or not db.session.get(DocumentType, int(doc_type_id_raw)):
            errors.append("Please choose a valid document type.")

        normalized_formats, fmt_errors = _normalize_formats(raw_formats)
        errors.extend(fmt_errors)

        try:
            max_size_mb = int(max_size_raw)
            if not (1 <= max_size_mb <= 25):
                errors.append("Max file size must be between 1 and 25 MB.")
        except ValueError:
            errors.append("Max file size must be a whole number (MB).")
            max_size_mb = 5

        if not errors:
            doc_type_id = int(doc_type_id_raw)
            exists = DocumentRequirement.query.filter_by(
                scheme_name=scheme_name,
                document_type_id=doc_type_id,
            ).first()
            if exists:
                errors.append("A requirement for this scheme and document type already exists.")

        if errors:
            for msg in errors:
                flash(msg, "danger")
        else:
            req = DocumentRequirement(
                scheme_name=scheme_name,
                document_type_id=int(doc_type_id_raw),
                is_mandatory=is_mandatory,
                is_enabled=True,
                allowed_formats=normalized_formats,
                max_size_mb=max_size_mb,
                required_fields_json=_parse_required_fields(required_fields_raw),
                guidance_text=guidance_text,
            )
            db.session.add(req)
            db.session.commit()
            log_audit_event(
                action="REQUIREMENT_CREATED",
                entity_type="document_requirement",
                entity_id=req.id,
                details={"scheme": scheme_name, "doc_type_id": req.document_type_id},
            )
            flash("Checklist requirement added successfully.", "success")
            return redirect(url_for("admin.manage_requirements"))

    doc_types = DocumentType.query.order_by(DocumentType.name.asc()).all()
    requirements = (
        DocumentRequirement.query.order_by(
            DocumentRequirement.scheme_name.asc(),
            DocumentRequirement.is_mandatory.desc(),
            DocumentRequirement.id.asc(),
        ).all()
    )
    return render_template(
        "admin/requirements.html",
        doc_types=doc_types,
        requirements=requirements,
    )


@admin_bp.route("/document-types", methods=["POST"])
@login_required
@admin_required
def create_document_type():
    """Add a new master document type category."""
    code = request.form.get("code", "").strip().lower().replace(" ", "_")
    name = request.form.get("name", "").strip()
    description = request.form.get("description", "").strip() or None

    if len(code) < 2 or len(name) < 2:
        flash("Document type code and name are required (min 2 characters).", "danger")
        return redirect(url_for("admin.manage_requirements"))

    if DocumentType.query.filter_by(code=code).first():
        flash(f"Document type with code '{code}' already exists.", "danger")
        return redirect(url_for("admin.manage_requirements"))

    doc_type = DocumentType(code=code, name=name, description=description, is_active=True)
    db.session.add(doc_type)
    db.session.commit()
    log_audit_event(
        action="DOC_TYPE_CREATED",
        entity_type="document_type",
        entity_id=doc_type.id,
        details={"code": code, "name": name},
    )
    flash(f"Document type '{name}' created.", "success")
    return redirect(url_for("admin.manage_requirements"))


@admin_bp.route("/requirements/<int:req_id>/edit", methods=["POST"])
@login_required
@admin_required
def edit_requirement(req_id: int):
    """Modify an existing document requirement's mandatory status, formats, or size limit."""
    req = db.session.get(DocumentRequirement, req_id)
    if not req:
        abort(404)

    normalized_formats, fmt_errors = _normalize_formats(request.form.get("allowed_formats", ""))
    errors = list(fmt_errors)

    try:
        max_size_mb = int(request.form.get("max_size_mb", req.max_size_mb))
        if not (1 <= max_size_mb <= 25):
            errors.append("Max file size must be between 1 and 25 MB.")
    except ValueError:
        errors.append("Max file size must be an integer.")
        max_size_mb = req.max_size_mb

    if errors:
        for msg in errors:
            flash(msg, "danger")
        return redirect(url_for("admin.manage_requirements"))

    req.is_mandatory = bool(request.form.get("is_mandatory"))
    req.allowed_formats = normalized_formats
    req.max_size_mb = max_size_mb
    req.required_fields_json = _parse_required_fields(request.form.get("required_fields", ""))
    req.guidance_text = request.form.get("guidance_text", "").strip() or None
    db.session.commit()

    log_audit_event(
        action="REQUIREMENT_UPDATED",
        entity_type="document_requirement",
        entity_id=req.id,
        details={
            "is_mandatory": req.is_mandatory,
            "allowed_formats": req.allowed_formats,
            "max_size_mb": req.max_size_mb,
        },
    )
    flash(f"Updated checklist rule for {req.document_type.name}.", "success")
    return redirect(url_for("admin.manage_requirements"))


@admin_bp.route("/requirements/<int:req_id>/toggle", methods=["POST"])
@login_required
@admin_required
def toggle_requirement(req_id: int):
    """Enable or disable a document checklist requirement."""
    req = db.session.get(DocumentRequirement, req_id)
    if not req:
        abort(404)
    req.is_enabled = not bool(req.is_enabled)
    db.session.commit()
    state_label = "enabled" if req.is_enabled else "disabled"
    log_audit_event(
        action="REQUIREMENT_TOGGLED",
        entity_type="document_requirement",
        entity_id=req.id,
        details={"scheme": req.scheme_name, "document_type": req.document_type.name, "is_enabled": req.is_enabled},
    )
    flash(f"Requirement '{req.document_type.name}' has been {state_label}.", "info")
    return redirect(url_for("admin.manage_requirements"))


@admin_bp.route("/requirements/<int:req_id>/delete", methods=["POST"])
@login_required
@admin_required
def delete_requirement(req_id: int):
    """Delete a checklist requirement."""
    req = db.session.get(DocumentRequirement, req_id)
    if not req:
        abort(404)
    doc_name = req.document_type.name
    scheme = req.scheme_name
    db.session.delete(req)
    db.session.commit()

    log_audit_event(
        action="REQUIREMENT_DELETED",
        entity_type="document_requirement",
        entity_id=req_id,
        details={"scheme": scheme, "document_type": doc_name},
    )
    flash(f"Removed requirement '{doc_name}' from '{scheme}'.", "info")
    return redirect(url_for("admin.manage_requirements"))


@admin_bp.route("/applications/<int:app_id>/status", methods=["POST"])
@login_required
@admin_required
def update_application_status(app_id: int):
    """Allow an administrator to update review status and reviewer note."""
    application = db.session.get(Application, app_id)
    if not application:
        abort(404)

    new_status = request.form.get("status", "").strip()
    note = request.form.get("notes", "").strip()
    if new_status not in ALLOWED_APP_STATUSES:
        flash("Invalid application status selected.", "danger")
        return redirect(url_for("applications.application_detail", app_id=app_id))

    old_status = application.status
    application.status = new_status
    if note:
        application.notes = note

    db.session.add(
        Notification(
            user_id=application.applicant_id,
            application_id=application.id,
            title=f"Application Status Updated: {application.reference_code}",
            message=f"Administrator changed status from '{old_status}' to '{new_status}'.",
            channel="in_app",
        )
    )
    db.session.commit()

    log_audit_event(
        action="ADMIN_STATUS_UPDATED",
        entity_type="application",
        entity_id=application.id,
        details={"old_status": old_status, "new_status": new_status},
    )
    flash(f"Application status updated to '{new_status}'.", "success")
    return redirect(url_for("applications.application_detail", app_id=app_id))


@admin_bp.route("/audit-logs")
@login_required
@admin_required
def audit_logs():
    """Display system audit log trail with action filtering."""
    action_filter = request.args.get("action", "").strip()
    query = AuditLog.query.order_by(AuditLog.created_at.desc())
    if action_filter:
        query = query.filter(AuditLog.action.ilike(f"%{action_filter}%"))
    logs = query.limit(100).all()
    return render_template("admin/audit_logs.html", logs=logs, action_filter=action_filter)
