"""Applicant and application workflow routes (CRUD, upload, validation, checklist, reports)."""

import json
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from flask_login import current_user, login_required

from app.extensions import db
from app.models import (
    Application,
    AuditLog,
    DocumentRequirement,
    DocumentType,
    ExtractedField,
    Notification,
    UploadedDocument,
    ValidationResult,
)
from app.services.ocr_service import process_document_ocr
from app.services.report_service import build_validation_report_pdf
from app.services.upload_service import (
    UploadValidationError,
    remove_stored_file,
    validate_and_store_upload,
)
from app.services.validation_service import (
    build_correction_checklist,
    execute_validation_and_integrations,
)
from app.utils.decorators import applicant_required, log_audit_event

applications_bp = Blueprint("applications", __name__)


def _get_authorized_application(app_id: int) -> Application:
    """Fetch an application and verify ownership (applicant owner or admin)."""
    application = db.session.get(Application, app_id)
    if not application:
        abort(404)
    if not (current_user.is_admin or application.applicant_id == current_user.id):
        log_audit_event(
            action="ACCESS_DENIED",
            entity_type="application",
            entity_id=app_id,
            details={"reason": "ownership_mismatch"},
            user_id=current_user.id,
        )
        abort(403)
    return application


def _get_configured_schemes() -> list[str]:
    """Return sorted distinct scheme names from DocumentRequirement."""
    rows = db.session.query(DocumentRequirement.scheme_name).distinct().order_by(DocumentRequirement.scheme_name).all()
    schemes = [r[0] for r in rows]
    if not schemes:
        schemes = ["State Merit Scholarship 2026"]
    return schemes


def _parse_optional_date(raw_val: str | None, field_label: str, errors: list[str]) -> date | None:
    """Parse YYYY-MM-DD string or record a user-friendly validation error."""
    cleaned = (raw_val or "").strip()
    if not cleaned:
        return None
    try:
        return date.fromisoformat(cleaned)
    except ValueError:
        errors.append(f"{field_label} must be a valid date (YYYY-MM-DD).")
        return None


def _parse_optional_decimal(raw_val: str | None, field_label: str, errors: list[str]) -> Decimal | None:
    """Parse non-negative decimal currency input."""
    cleaned = (raw_val or "").strip()
    if not cleaned:
        return None
    try:
        val = Decimal(cleaned)
        if val < 0:
            errors.append(f"{field_label} cannot be negative.")
            return None
        return val
    except InvalidOperation:
        errors.append(f"{field_label} must be a valid numeric amount.")
        return None


def _generate_reference_code() -> str:
    """Generate a collision-free human-readable application reference code."""
    while True:
        code = f"FG-2026-{uuid.uuid4().hex[:6].upper()}"
        if not Application.query.filter_by(reference_code=code).first():
            return code


@applications_bp.route("/applications/new", methods=["GET", "POST"])
@login_required
@applicant_required
def create_application():
    """Create a new pre-submission application."""
    schemes = _get_configured_schemes()
    if request.method == "POST":
        scheme_name = request.form.get("scheme_name", "").strip()
        applicant_name = request.form.get("applicant_name_entered", "").strip()
        notes = request.form.get("notes", "").strip() or None

        errors: list[str] = []
        if not scheme_name:
            errors.append("Please select a scholarship or e-governance scheme.")
        if len(applicant_name) < 2:
            errors.append("Applicant full name must be at least 2 characters.")

        dob = _parse_optional_date(request.form.get("applicant_dob_entered"), "Date of birth", errors)
        cert_date = _parse_optional_date(request.form.get("certificate_date_entered"), "Certificate date", errors)
        income = _parse_optional_decimal(request.form.get("declared_income"), "Declared annual income", errors)

        if errors:
            for msg in errors:
                flash(msg, "danger")
            return (
                render_template(
                    "applications/create.html",
                    schemes=schemes,
                    form_data=request.form,
                ),
                400,
            )

        app_record = Application(
            reference_code=_generate_reference_code(),
            applicant_id=current_user.id,
            scheme_name=scheme_name,
            applicant_name_entered=applicant_name,
            applicant_dob_entered=dob,
            declared_income=income,
            certificate_date_entered=cert_date,
            status="draft",
            overall_validation_status="PENDING",
            notes=notes,
        )
        db.session.add(app_record)
        db.session.flush()

        db.session.add(
            Notification(
                user_id=current_user.id,
                application_id=app_record.id,
                title=f"Application Created: {app_record.reference_code}",
                message="Upload your required supporting documents and run pre-submission verification.",
                channel="in_app",
            )
        )
        db.session.commit()

        log_audit_event(
            action="APPLICATION_CREATED",
            entity_type="application",
            entity_id=app_record.id,
            details={"reference_code": app_record.reference_code, "scheme": scheme_name},
        )
        flash(f"Application {app_record.reference_code} created. Now upload your supporting documents.", "success")
        return redirect(url_for("applications.upload_documents", app_id=app_record.id))

    return render_template(
        "applications/create.html",
        schemes=schemes,
        form_data={"applicant_name_entered": current_user.full_name},
    )


@applications_bp.route("/applications/<int:app_id>")
@login_required
def application_detail(app_id: int):
    """Display comprehensive details for a single application."""
    application = _get_authorized_application(app_id)
    requirements = (
        DocumentRequirement.query.filter_by(scheme_name=application.scheme_name, is_enabled=True)
        .order_by(DocumentRequirement.is_mandatory.desc(), DocumentRequirement.id.asc())
        .all()
    )
    uploaded_docs = (
        UploadedDocument.query.filter_by(application_id=application.id)
        .order_by(UploadedDocument.uploaded_at.desc())
        .all()
    )
    validation_results = (
        ValidationResult.query.filter_by(application_id=application.id)
        .order_by(ValidationResult.id.asc())
        .all()
    )
    audit_entries = (
        AuditLog.query.filter_by(entity_type="application", entity_id=str(application.id))
        .order_by(AuditLog.created_at.desc())
        .limit(10)
        .all()
    )

    uploaded_type_ids = {d.document_type_id for d in uploaded_docs}
    mandatory_reqs = [r for r in requirements if r.is_mandatory]
    completed_mandatory = sum(1 for r in mandatory_reqs if r.document_type_id in uploaded_type_ids)
    progress_pct = int((completed_mandatory / len(mandatory_reqs)) * 100) if mandatory_reqs else 100

    return render_template(
        "applications/detail.html",
        application=application,
        requirements=requirements,
        uploaded_docs=uploaded_docs,
        uploaded_type_ids=uploaded_type_ids,
        validation_results=validation_results,
        audit_entries=audit_entries,
        progress_pct=progress_pct,
        completed_mandatory=completed_mandatory,
        total_mandatory=len(mandatory_reqs),
    )


@applications_bp.route("/applications/<int:app_id>/edit", methods=["GET", "POST"])
@login_required
def edit_application(app_id: int):
    """Update entered application metadata fields."""
    application = _get_authorized_application(app_id)
    schemes = _get_configured_schemes()

    if request.method == "POST":
        scheme_name = request.form.get("scheme_name", "").strip()
        applicant_name = request.form.get("applicant_name_entered", "").strip()
        notes = request.form.get("notes", "").strip() or None

        errors: list[str] = []
        if not scheme_name:
            errors.append("Scheme name is required.")
        if len(applicant_name) < 2:
            errors.append("Applicant full name must be at least 2 characters.")

        dob = _parse_optional_date(request.form.get("applicant_dob_entered"), "Date of birth", errors)
        cert_date = _parse_optional_date(request.form.get("certificate_date_entered"), "Certificate date", errors)
        income = _parse_optional_decimal(request.form.get("declared_income"), "Declared annual income", errors)

        if errors:
            for msg in errors:
                flash(msg, "danger")
            return (
                render_template(
                    "applications/edit.html",
                    application=application,
                    schemes=schemes,
                    form_data=request.form,
                ),
                400,
            )

        application.scheme_name = scheme_name
        application.applicant_name_entered = applicant_name
        application.applicant_dob_entered = dob
        application.declared_income = income
        application.certificate_date_entered = cert_date
        application.notes = notes
        db.session.commit()

        log_audit_event(
            action="APPLICATION_UPDATED",
            entity_type="application",
            entity_id=application.id,
            details={"reference_code": application.reference_code},
        )
        flash("Application details updated. Re-run validation to refresh checks.", "success")
        return redirect(url_for("applications.application_detail", app_id=application.id))

    form_data = {
        "scheme_name": application.scheme_name,
        "applicant_name_entered": application.applicant_name_entered,
        "applicant_dob_entered": application.applicant_dob_entered.isoformat() if application.applicant_dob_entered else "",
        "declared_income": str(application.declared_income) if application.declared_income is not None else "",
        "certificate_date_entered": (
            application.certificate_date_entered.isoformat() if application.certificate_date_entered else ""
        ),
        "notes": application.notes or "",
    }
    return render_template("applications/edit.html", application=application, schemes=schemes, form_data=form_data)


@applications_bp.route("/applications/<int:app_id>/delete", methods=["POST"])
@login_required
def delete_application(app_id: int):
    """Delete an application and clean up its uploaded files on disk."""
    application = _get_authorized_application(app_id)
    ref = application.reference_code
    for doc in application.uploaded_documents.all():
        remove_stored_file(doc.file_path)

    db.session.delete(application)
    db.session.commit()

    log_audit_event(
        action="APPLICATION_DELETED",
        entity_type="application",
        entity_id=app_id,
        details={"reference_code": ref},
    )
    flash(f"Application {ref} deleted.", "info")
    return redirect(url_for("main.dashboard"))


def _save_and_extract_document(application: Application, doc_type: DocumentType, req: DocumentRequirement | None, file_obj) -> UploadedDocument:
    """Validate, store, audit-log, and run OCR on an uploaded document."""
    allowed_formats = req.allowed_formats if req else "pdf,jpg,jpeg,png"
    max_size_mb = req.max_size_mb if req else 5
    meta = validate_and_store_upload(
        file_obj,
        current_app.config["UPLOAD_FOLDER"],
        application.id,
        allowed_formats,
        max_size_mb,
    )
    doc_record = UploadedDocument(
        application_id=application.id,
        document_type_id=doc_type.id,
        **meta,
        ocr_status="pending",
    )
    db.session.add(doc_record)
    db.session.flush()
    log_audit_event(
        action="DOCUMENT_UPLOADED",
        entity_type="uploaded_document",
        entity_id=doc_record.id,
        details={
            "application_id": application.id,
            "document_type": doc_type.code,
            "filename": doc_record.original_filename,
            "mime": doc_record.mime_type,
        },
    )
    process_document_ocr(doc_record, tesseract_cmd=current_app.config.get("TESSERACT_CMD"))
    return doc_record


@applications_bp.route("/applications/<int:app_id>/upload", methods=["GET", "POST"])
@login_required
def upload_documents(app_id: int):
    """Secure multi-file document upload page for an application."""
    application = _get_authorized_application(app_id)
    requirements = (
        DocumentRequirement.query.filter_by(scheme_name=application.scheme_name, is_enabled=True)
        .order_by(DocumentRequirement.is_mandatory.desc(), DocumentRequirement.id.asc())
        .all()
    )
    req_by_type_id = {r.document_type_id: r for r in requirements}
    all_doc_types = DocumentType.query.filter_by(is_active=True).order_by(DocumentType.name).all()

    if request.method == "POST":
        uploaded_count = 0
        upload_errors: list[str] = []

        # Mode A: Batch multi-slot inputs named `file_<document_type_id>`
        slot_files_found = False
        for key in request.files:
            if not key.startswith("file_"):
                continue
            type_id_str = key.removeprefix("file_")
            if not type_id_str.isdigit():
                continue
            doc_type_id = int(type_id_str)
            doc_type = db.session.get(DocumentType, doc_type_id)
            if not doc_type:
                continue

            for file_obj in request.files.getlist(key):
                if not file_obj or not file_obj.filename:
                    continue
                slot_files_found = True
                try:
                    _save_and_extract_document(application, doc_type, req_by_type_id.get(doc_type_id), file_obj)
                    uploaded_count += 1
                except UploadValidationError as exc:
                    upload_errors.append(f"{doc_type.name} ({file_obj.filename}): {exc}")

        # Mode B: Single-selector upload (`document_type_id` + `documents`)
        if not slot_files_found and "documents" in request.files:
            doc_type_id_raw = request.form.get("document_type_id", "")
            files_list = [f for f in request.files.getlist("documents") if f and f.filename]
            if not files_list:
                upload_errors.append("Please choose at least one file (PDF, JPG, or PNG) to upload.")
            elif not doc_type_id_raw.isdigit() or not db.session.get(DocumentType, int(doc_type_id_raw)):
                upload_errors.append("Please select a valid document type.")
            else:
                doc_type_id = int(doc_type_id_raw)
                doc_type = db.session.get(DocumentType, doc_type_id)
                for file_obj in files_list:
                    try:
                        _save_and_extract_document(application, doc_type, req_by_type_id.get(doc_type_id), file_obj)
                        uploaded_count += 1
                    except UploadValidationError as exc:
                        upload_errors.append(f"{doc_type.name} ({file_obj.filename}): {exc}")
        elif not slot_files_found and uploaded_count == 0 and not upload_errors:
            upload_errors.append("No files were selected. Choose one or more documents before uploading.")

        db.session.commit()

        if uploaded_count > 0:
            flash(f"Successfully uploaded {uploaded_count} document(s).", "success")
        for err in upload_errors:
            flash(err, "danger")

        status_code = 400 if (upload_errors and uploaded_count == 0) else 200
        if status_code == 200 and not upload_errors:
            return redirect(url_for("applications.upload_documents", app_id=application.id))

        uploaded_docs = (
            UploadedDocument.query.filter_by(application_id=application.id)
            .order_by(UploadedDocument.uploaded_at.desc())
            .all()
        )
        return (
            render_template(
                "applications/upload.html",
                application=application,
                requirements=requirements,
                all_doc_types=all_doc_types,
                uploaded_docs=uploaded_docs,
                uploaded_type_ids={d.document_type_id for d in uploaded_docs},
            ),
            status_code,
        )

    uploaded_docs = (
        UploadedDocument.query.filter_by(application_id=application.id)
        .order_by(UploadedDocument.uploaded_at.desc())
        .all()
    )
    return render_template(
        "applications/upload.html",
        application=application,
        requirements=requirements,
        all_doc_types=all_doc_types,
        uploaded_docs=uploaded_docs,
        uploaded_type_ids={d.document_type_id for d in uploaded_docs},
    )


@applications_bp.route("/documents/<int:doc_id>/ocr", methods=["POST"])
@login_required
def run_document_ocr(doc_id: int):
    """Run or re-run OCR extraction on an uploaded document."""
    doc = db.session.get(UploadedDocument, doc_id)
    if not doc:
        abort(404)
    _get_authorized_application(doc.application_id)

    summary = process_document_ocr(doc, tesseract_cmd=current_app.config.get("TESSERACT_CMD"))
    log_audit_event(
        action="OCR_EXTRACTED",
        entity_type="uploaded_document",
        entity_id=doc.id,
        details=summary,
    )
    if summary["ocr_status"] == "completed":
        flash(f"OCR extracted {summary['fields_count']} field(s) from '{doc.original_filename}'.", "success")
    else:
        flash(
            f"OCR status for '{doc.original_filename}': {summary['ocr_status']}. "
            f"{summary['error'] or 'Please enter or correct fields manually below.'}",
            "warning",
        )
    return redirect(url_for("applications.review_document_ocr", doc_id=doc.id))


@applications_bp.route("/documents/<int:doc_id>/review", methods=["GET", "POST"])
@login_required
def review_document_ocr(doc_id: int):
    """Review OCR-extracted fields with confidence indicators and allow manual correction."""
    doc = db.session.get(UploadedDocument, doc_id)
    if not doc:
        abort(404)
    application = _get_authorized_application(doc.application_id)
    fields = ExtractedField.query.filter_by(uploaded_document_id=doc.id).order_by(ExtractedField.id.asc()).all()

    if request.method == "POST":
        updated_fields: list[str] = []
        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)

        for field in fields:
            input_key = f"field_{field.id}"
            if input_key not in request.form:
                continue
            new_val = request.form.get(input_key, "").strip() or None
            if new_val != field.field_value:
                field.field_value = new_val
                field.is_manually_corrected = True
                field.confidence_score = 1.0 if new_val else 0.0
                field.corrected_by_user_id = current_user.id
                field.corrected_at = now_utc
                updated_fields.append(field.field_name)

        # Support adding a custom/missing field manually
        extra_name = request.form.get("new_field_name", "").strip().lower().replace(" ", "_")
        extra_val = request.form.get("new_field_value", "").strip()
        if extra_name and extra_val:
            existing_extra = ExtractedField.query.filter_by(
                uploaded_document_id=doc.id,
                field_name=extra_name,
            ).first()
            if existing_extra:
                existing_extra.field_value = extra_val
                existing_extra.is_manually_corrected = True
                existing_extra.confidence_score = 1.0
                existing_extra.corrected_by_user_id = current_user.id
                existing_extra.corrected_at = now_utc
            else:
                db.session.add(
                    ExtractedField(
                        uploaded_document_id=doc.id,
                        field_name=extra_name,
                        field_value=extra_val,
                        confidence_score=1.0,
                        is_manually_corrected=True,
                        corrected_by_user_id=current_user.id,
                        corrected_at=now_utc,
                    )
                )
            updated_fields.append(extra_name)

        db.session.commit()
        if updated_fields:
            log_audit_event(
                action="OCR_FIELD_CORRECTED",
                entity_type="uploaded_document",
                entity_id=doc.id,
                details={"application_id": application.id, "updated_fields": updated_fields},
            )
            flash(f"Saved manual corrections for: {', '.join(updated_fields)}.", "success")
        else:
            flash("No changes were made to extracted fields.", "info")

        return redirect(url_for("applications.review_document_ocr", doc_id=doc.id))

    return render_template(
        "applications/ocr_review.html",
        application=application,
        doc=doc,
        fields=fields,
    )


@applications_bp.route("/documents/<int:doc_id>/download")
@login_required
def download_document(doc_id: int):
    """Serve an uploaded file securely after ownership/admin verification."""
    doc = db.session.get(UploadedDocument, doc_id)
    if not doc:
        abort(404)
    _get_authorized_application(doc.application_id)
    return send_file(
        doc.file_path,
        mimetype=doc.mime_type,
        as_attachment=False,
        download_name=doc.original_filename,
    )


@applications_bp.route("/documents/<int:doc_id>/delete", methods=["POST"])
@login_required
def delete_document(doc_id: int):
    """Remove an uploaded document from storage and database."""
    doc = db.session.get(UploadedDocument, doc_id)
    if not doc:
        abort(404)
    application = _get_authorized_application(doc.application_id)
    filename = doc.original_filename
    remove_stored_file(doc.file_path)
    db.session.delete(doc)
    db.session.commit()

    log_audit_event(
        action="DOCUMENT_DELETED",
        entity_type="uploaded_document",
        entity_id=doc_id,
        details={"application_id": application.id, "filename": filename},
    )
    flash(f"Removed '{filename}'.", "info")
    return redirect(url_for("applications.upload_documents", app_id=application.id))


@applications_bp.route("/documents/<int:doc_id>/replace", methods=["POST"])
@login_required
def replace_document(doc_id: int):
    """Replace an uploaded document with a corrected file and re-run OCR extraction."""
    doc = db.session.get(UploadedDocument, doc_id)
    if not doc:
        abort(404)
    application = _get_authorized_application(doc.application_id)

    replacement_file = request.files.get("replacement_file")
    req = DocumentRequirement.query.filter_by(
        scheme_name=application.scheme_name,
        document_type_id=doc.document_type_id,
        is_enabled=True,
    ).first()
    allowed_formats = req.allowed_formats if req else "pdf,jpg,jpeg,png"
    max_size_mb = req.max_size_mb if req else 5

    try:
        meta = validate_and_store_upload(
            replacement_file,
            current_app.config["UPLOAD_FOLDER"],
            application.id,
            allowed_formats,
            max_size_mb,
        )
    except UploadValidationError as exc:
        flash(f"Could not replace '{doc.original_filename}': {exc}", "danger")
        return redirect(url_for("applications.upload_documents", app_id=application.id))

    old_filename = doc.original_filename
    remove_stored_file(doc.file_path)
    ExtractedField.query.filter_by(uploaded_document_id=doc.id).delete()

    doc.original_filename = meta["original_filename"]
    doc.stored_filename = meta["stored_filename"]
    doc.file_path = meta["file_path"]
    doc.mime_type = meta["mime_type"]
    doc.file_extension = meta["file_extension"]
    doc.file_size_bytes = meta["file_size_bytes"]
    doc.sha256_hash = meta["sha256_hash"]
    doc.ocr_status = "pending"
    doc.ocr_raw_text = None
    doc.uploaded_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.session.commit()

    process_document_ocr(doc, tesseract_cmd=current_app.config.get("TESSERACT_CMD"))
    log_audit_event(
        action="DOCUMENT_REPLACED",
        entity_type="uploaded_document",
        entity_id=doc.id,
        details={
            "application_id": application.id,
            "old_filename": old_filename,
            "new_filename": doc.original_filename,
        },
    )
    flash(f"Replaced '{old_filename}' with '{doc.original_filename}' and re-ran OCR.", "success")
    return redirect(url_for("applications.upload_documents", app_id=application.id))


@applications_bp.route("/applications/<int:app_id>/validate", methods=["POST"])
@login_required
def run_validation(app_id: int):
    """Trigger deterministic pre-submission validation, RAG explanations, and n8n dispatch."""
    application = _get_authorized_application(app_id)
    summary = execute_validation_and_integrations(
        application,
        triggered_by_user_id=current_user.id,
        ai_provider=current_app.config.get("AI_PROVIDER", "fallback"),
        ai_api_key=current_app.config.get("AI_API_KEY", ""),
        ai_model=current_app.config.get("AI_MODEL", ""),
        n8n_webhook_url=current_app.config.get("N8N_WEBHOOK_URL", ""),
    )

    log_audit_event(
        action="VALIDATION_RUN",
        entity_type="application",
        entity_id=application.id,
        details=summary,
    )

    overall = summary["overall_status"]
    category = "success" if overall == "PASS" else ("warning" if overall == "WARNING" else "danger")
    flash(
        f"Validation finished with status {overall} "
        f"({summary['counts']['PASS']} PASS, {summary['counts']['WARNING']} WARNING, {summary['counts']['ERROR']} ERROR).",
        category,
    )
    return redirect(url_for("applications.validation_results", app_id=application.id))


@applications_bp.route("/applications/<int:app_id>/validation")
@login_required
def validation_results(app_id: int):
    """Display deterministic validation results for an application."""
    application = _get_authorized_application(app_id)
    results = (
        ValidationResult.query.filter_by(application_id=application.id)
        .order_by(ValidationResult.id.asc())
        .all()
    )
    counts = {
        "PASS": sum(1 for r in results if r.status == "PASS"),
        "WARNING": sum(1 for r in results if r.status == "WARNING"),
        "ERROR": sum(1 for r in results if r.status == "ERROR"),
    }
    return render_template(
        "applications/validation_results.html",
        application=application,
        results=results,
        counts=counts,
    )


@applications_bp.route("/applications/<int:app_id>/checklist")
@login_required
def correction_checklist(app_id: int):
    """Display actionable correction checklist of all errors and warnings."""
    application = _get_authorized_application(app_id)
    results = (
        ValidationResult.query.filter_by(application_id=application.id)
        .order_by(ValidationResult.id.asc())
        .all()
    )
    checklist_items = build_correction_checklist(results)
    passed_items = [r for r in results if r.status == "PASS"]

    return render_template(
        "applications/checklist.html",
        application=application,
        has_run_validation=len(results) > 0,
        action_items=checklist_items,
        passed_items=passed_items,
    )


@applications_bp.route("/applications/<int:app_id>/report")
@login_required
def view_report(app_id: int):
    """Render printable pre-submission verification report."""
    application = _get_authorized_application(app_id)
    results = ValidationResult.query.filter_by(application_id=application.id).order_by(ValidationResult.id.asc()).all()
    docs = UploadedDocument.query.filter_by(application_id=application.id).all()
    counts = {
        "PASS": sum(1 for r in results if r.status == "PASS"),
        "WARNING": sum(1 for r in results if r.status == "WARNING"),
        "ERROR": sum(1 for r in results if r.status == "ERROR"),
    }
    return render_template(
        "applications/report.html",
        application=application,
        results=results,
        docs=docs,
        counts=counts,
    )


@applications_bp.route("/applications/<int:app_id>/report.json")
@login_required
def download_report_json(app_id: int):
    """Download structured JSON pre-submission validation report."""
    application = _get_authorized_application(app_id)
    results = ValidationResult.query.filter_by(application_id=application.id).order_by(ValidationResult.id.asc()).all()
    docs = UploadedDocument.query.filter_by(application_id=application.id).all()

    report = {
        "platform": "FormGuard AI",
        "disclaimer": (
            "This report reflects pre-submission completeness, format, and cross-document consistency checks only. "
            "It does not verify legal document authenticity."
        ),
        "application": {
            "id": application.id,
            "reference_code": application.reference_code,
            "scheme_name": application.scheme_name,
            "applicant_name_entered": application.applicant_name_entered,
            "status": application.status,
            "overall_validation_status": application.overall_validation_status,
        },
        "uploaded_documents": [
            {
                "id": d.id,
                "document_type": d.document_type.name,
                "original_filename": d.original_filename,
                "mime_type": d.mime_type,
                "file_size_bytes": d.file_size_bytes,
                "sha256_hash": d.sha256_hash,
            }
            for d in docs
        ],
        "validation_results": [
            {
                "rule_code": r.rule_code,
                "category": r.category,
                "status": r.status,
                "message": r.message,
                "expected_value": r.expected_value,
                "actual_value": r.actual_value,
                "guidance": r.guidance,
            }
            for r in results
        ],
    }

    log_audit_event(
        action="REPORT_DOWNLOADED",
        entity_type="application",
        entity_id=application.id,
        details={"format": "json"},
    )
    response = jsonify(report)
    response.headers["Content-Disposition"] = f"attachment; filename={application.reference_code}_report.json"
    return response


@applications_bp.route("/applications/<int:app_id>/report.pdf")
@login_required
def download_report_pdf(app_id: int):
    """Download a formatted PDF pre-submission verification report."""
    application = _get_authorized_application(app_id)
    results = ValidationResult.query.filter_by(application_id=application.id).order_by(ValidationResult.id.asc()).all()
    docs = UploadedDocument.query.filter_by(application_id=application.id).all()
    pdf_bytes = build_validation_report_pdf(application, docs, results)

    log_audit_event(
        action="REPORT_DOWNLOADED",
        entity_type="application",
        entity_id=application.id,
        details={"format": "pdf"},
    )
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={application.reference_code}_report.pdf"},
    )


@applications_bp.route("/notifications/<int:notif_id>/read", methods=["POST"])
@login_required
def mark_notification_read(notif_id: int):
    """Mark an applicant/admin notification as read."""
    notif = db.session.get(Notification, notif_id)
    if not notif:
        abort(404)
    if notif.user_id != current_user.id and not current_user.is_admin:
        abort(403)
    notif.is_read = True
    db.session.commit()
    return redirect(request.referrer or url_for("main.dashboard"))
