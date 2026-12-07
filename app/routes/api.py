"""REST API v1 endpoints for FormGuard AI."""

import hmac
import json
import shutil
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request, session
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import text

from app.extensions import db
from app.models import (
    Application,
    DocumentRequirement,
    DocumentType,
    ExtractedField,
    Notification,
    UploadedDocument,
    User,
    ValidationResult,
)
from app.routes.auth import validate_registration_input
from app.services.ocr_service import process_document_ocr
from app.services.rag_service import (
    SUGGESTED_QUESTIONS,
    answer_chatbot_query,
    answer_checklist_question,
)
from app.services.upload_service import UploadValidationError, remove_stored_file, validate_and_store_upload
from app.services.validation_service import (
    build_correction_checklist,
    execute_validation_and_integrations,
)
from app.utils.decorators import admin_required, log_audit_event

api_bp = Blueprint("api", __name__, url_prefix="/api/v1")


def _api_authorized_app(app_id: int) -> tuple[Application | None, tuple | None]:
    """Return application if user is owner or admin, else JSON error response tuple."""
    application = db.session.get(Application, app_id)
    if not application:
        return None, (jsonify({"error": "Application not found"}), 404)
    if not (current_user.is_admin or application.applicant_id == current_user.id):
        return None, (jsonify({"error": "Forbidden: you do not own this application"}), 403)
    return application, None


def _serialize_application(app_record: Application) -> dict:
    """Serialize Application ORM record to JSON-safe dictionary."""
    return {
        "id": app_record.id,
        "reference_code": app_record.reference_code,
        "applicant_id": app_record.applicant_id,
        "scheme_name": app_record.scheme_name,
        "applicant_name_entered": app_record.applicant_name_entered,
        "applicant_dob_entered": (
            app_record.applicant_dob_entered.isoformat() if app_record.applicant_dob_entered else None
        ),
        "declared_income": str(app_record.declared_income) if app_record.declared_income is not None else None,
        "certificate_date_entered": (
            app_record.certificate_date_entered.isoformat() if app_record.certificate_date_entered else None
        ),
        "status": app_record.status,
        "overall_validation_status": app_record.overall_validation_status,
        "created_at": app_record.created_at.isoformat() if app_record.created_at else None,
    }


@api_bp.route("/health", methods=["GET"])
def api_health():
    """Return service and database connectivity status."""
    try:
        db.session.execute(text("SELECT 1"))
        return (
            jsonify(
                {
                    "service": "FormGuard AI",
                    "status": "healthy",
                    "database": {"connected": True, "dialect": db.engine.dialect.name},
                }
            ),
            200,
        )
    except Exception as exc:
        return (
            jsonify(
                {
                    "service": "FormGuard AI",
                    "status": "unhealthy",
                    "database": {"connected": False, "error": str(exc)},
                }
            ),
            500,
        )


@api_bp.route("/auth/register", methods=["POST"])
def api_register():
    """Register a new applicant account via JSON payload."""
    payload = request.get_json(silent=True) or {}
    full_name = str(payload.get("full_name", "")).strip()
    email = str(payload.get("email", "")).strip().lower()
    phone = str(payload.get("phone", "")).strip() or None
    password = str(payload.get("password", ""))
    confirm_password = str(payload.get("confirm_password", password))

    errors = validate_registration_input(full_name, email, password, confirm_password)
    if not errors and User.query.filter_by(email=email).first():
        return jsonify({"error": "Email already registered"}), 409

    if errors:
        return jsonify({"error": "Validation failed", "details": errors}), 400

    user = User(
        full_name=full_name,
        email=email,
        phone=phone,
        role="applicant",
        is_active_account=True,
    )
    user.set_password(password)
    db.session.add(user)
    db.session.commit()

    log_audit_event(
        action="API_USER_REGISTERED",
        entity_type="user",
        entity_id=user.id,
        details={"email": user.email},
        user_id=user.id,
    )
    return jsonify({"message": "Applicant registered", "user": user.to_dict()}), 201


@api_bp.route("/auth/login", methods=["POST"])
def api_login():
    """Authenticate credentials and establish session cookie."""
    payload = request.get_json(silent=True) or {}
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))

    user = User.query.filter_by(email=email).first()
    if not user or not user.check_password(password):
        return jsonify({"error": "Invalid email or password"}), 401

    if not user.is_active:
        return jsonify({"error": "Account is deactivated"}), 403

    login_user(user)
    log_audit_event(
        action="API_USER_LOGGED_IN",
        entity_type="user",
        entity_id=user.id,
        user_id=user.id,
    )
    return jsonify({"message": "Authenticated", "user": user.to_dict()}), 200


@api_bp.route("/auth/logout", methods=["POST"])
@login_required
def api_logout():
    """Sign out the current API session."""
    user_id = current_user.id
    logout_user()
    log_audit_event(
        action="API_USER_LOGGED_OUT",
        entity_type="user",
        entity_id=user_id,
        user_id=user_id,
    )
    return jsonify({"message": "Signed out"}), 200


@api_bp.route("/auth/me", methods=["GET"])
def api_me():
    """Return currently authenticated user profile or 401."""
    if not current_user.is_authenticated:
        return jsonify({"error": "Authentication required"}), 401
    return jsonify({"user": current_user.to_dict()}), 200


@api_bp.route("/checklist", methods=["GET"])
@login_required
def api_get_checklist():
    """Retrieve configured document checklist requirements (optionally filtered by scheme)."""
    scheme = request.args.get("scheme", "").strip()
    query = DocumentRequirement.query.filter_by(is_enabled=True)
    if scheme:
        query = query.filter_by(scheme_name=scheme)
    reqs = query.order_by(DocumentRequirement.scheme_name, DocumentRequirement.id).all()
    return (
        jsonify(
            {
                "requirements": [
                    {
                        "id": r.id,
                        "scheme_name": r.scheme_name,
                        "document_type_id": r.document_type_id,
                        "document_code": r.document_type.code,
                        "document_name": r.document_type.name,
                        "is_mandatory": r.is_mandatory,
                        "allowed_formats": r.allowed_formats.split(","),
                        "max_size_mb": r.max_size_mb,
                        "required_fields": json.loads(r.required_fields_json or "[]"),
                        "guidance_text": r.guidance_text,
                    }
                    for r in reqs
                ]
            }
        ),
        200,
    )


@api_bp.route("/applications", methods=["GET", "POST"])
@login_required
def api_applications():
    """List applications (scoped by role) or create a new application."""
    if request.method == "GET":
        if current_user.is_admin:
            apps = Application.query.order_by(Application.created_at.desc()).all()
        else:
            apps = (
                Application.query.filter_by(applicant_id=current_user.id)
                .order_by(Application.created_at.desc())
                .all()
            )
        return jsonify({"applications": [_serialize_application(a) for a in apps]}), 200

    if current_user.is_admin:
        return jsonify({"error": "Only applicants create applications via this endpoint"}), 403

    payload = request.get_json(silent=True) or {}
    scheme_name = str(payload.get("scheme_name", "")).strip()
    applicant_name = str(payload.get("applicant_name_entered", "")).strip()
    if not scheme_name or len(applicant_name) < 2:
        return jsonify({"error": "scheme_name and applicant_name_entered are required"}), 400

    dob = None
    if payload.get("applicant_dob_entered"):
        try:
            dob = date.fromisoformat(str(payload["applicant_dob_entered"]))
        except ValueError:
            return jsonify({"error": "Invalid applicant_dob_entered; use YYYY-MM-DD"}), 400

    cert_date = None
    if payload.get("certificate_date_entered"):
        try:
            cert_date = date.fromisoformat(str(payload["certificate_date_entered"]))
        except ValueError:
            return jsonify({"error": "Invalid certificate_date_entered; use YYYY-MM-DD"}), 400

    income = None
    if payload.get("declared_income") is not None:
        try:
            income = Decimal(str(payload["declared_income"]))
        except InvalidOperation:
            return jsonify({"error": "Invalid declared_income"}), 400

    ref_code = f"FG-2026-{uuid.uuid4().hex[:6].upper()}"
    app_record = Application(
        reference_code=ref_code,
        applicant_id=current_user.id,
        scheme_name=scheme_name,
        applicant_name_entered=applicant_name,
        applicant_dob_entered=dob,
        declared_income=income,
        certificate_date_entered=cert_date,
        status="draft",
        overall_validation_status="PENDING",
    )
    db.session.add(app_record)
    db.session.commit()

    log_audit_event(
        action="API_APPLICATION_CREATED",
        entity_type="application",
        entity_id=app_record.id,
        details={"reference_code": ref_code},
    )
    return jsonify({"application": _serialize_application(app_record)}), 201


@api_bp.route("/applications/<int:app_id>", methods=["GET"])
@login_required
def api_application_detail(app_id: int):
    """Retrieve application metadata and uploaded document summaries."""
    application, err = _api_authorized_app(app_id)
    if err:
        return err

    docs = UploadedDocument.query.filter_by(application_id=application.id).all()
    return (
        jsonify(
            {
                "application": _serialize_application(application),
                "uploaded_documents": [
                    {
                        "id": d.id,
                        "document_type": d.document_type.name,
                        "original_filename": d.original_filename,
                        "mime_type": d.mime_type,
                        "file_size_bytes": d.file_size_bytes,
                        "ocr_status": d.ocr_status,
                    }
                    for d in docs
                ],
            }
        ),
        200,
    )


@api_bp.route("/applications/<int:app_id>/documents", methods=["POST"])
@login_required
def api_upload_document(app_id: int):
    """Upload a supporting document to an application via multipart/form-data."""
    application, err = _api_authorized_app(app_id)
    if err:
        return err

    doc_type_id_raw = request.form.get("document_type_id", "")
    file_obj = request.files.get("file")
    if not doc_type_id_raw.isdigit():
        return jsonify({"error": "Valid document_type_id is required"}), 400
    doc_type = db.session.get(DocumentType, int(doc_type_id_raw))
    if not doc_type:
        return jsonify({"error": "Document type not found"}), 404

    req = DocumentRequirement.query.filter_by(
        scheme_name=application.scheme_name,
        document_type_id=doc_type.id,
    ).first()
    allowed_formats = req.allowed_formats if req else "pdf,jpg,jpeg,png"
    max_size_mb = req.max_size_mb if req else 5

    try:
        meta = validate_and_store_upload(
            file_obj,
            current_app.config["UPLOAD_FOLDER"],
            application.id,
            allowed_formats,
            max_size_mb,
        )
    except UploadValidationError as exc:
        return jsonify({"error": str(exc)}), 400

    doc_record = UploadedDocument(
        application_id=application.id,
        document_type_id=doc_type.id,
        **meta,
        ocr_status="pending",
    )
    db.session.add(doc_record)
    db.session.flush()
    ocr_summary = process_document_ocr(doc_record, tesseract_cmd=current_app.config.get("TESSERACT_CMD"))
    log_audit_event(
        action="API_DOCUMENT_UPLOADED",
        entity_type="uploaded_document",
        entity_id=doc_record.id,
        details={"application_id": application.id, "filename": doc_record.original_filename, "ocr": ocr_summary},
    )
    return (
        jsonify(
            {
                "document": {
                    "id": doc_record.id,
                    "document_type": doc_type.name,
                    "original_filename": doc_record.original_filename,
                    "mime_type": doc_record.mime_type,
                    "file_size_bytes": doc_record.file_size_bytes,
                    "ocr_status": doc_record.ocr_status,
                },
                "ocr": ocr_summary,
            }
        ),
        201,
    )


@api_bp.route("/documents/<int:doc_id>/ocr", methods=["POST"])
@login_required
def api_run_ocr(doc_id: int):
    """Run OCR extraction on an uploaded document."""
    doc = db.session.get(UploadedDocument, doc_id)
    if not doc:
        return jsonify({"error": "Document not found"}), 404
    _, err = _api_authorized_app(doc.application_id)
    if err:
        return err

    summary = process_document_ocr(doc, tesseract_cmd=current_app.config.get("TESSERACT_CMD"))
    log_audit_event(
        action="API_OCR_EXTRACTED",
        entity_type="uploaded_document",
        entity_id=doc.id,
        details=summary,
    )
    fields = ExtractedField.query.filter_by(uploaded_document_id=doc.id).order_by(ExtractedField.id.asc()).all()
    return (
        jsonify(
            {
                "ocr": summary,
                "extracted_fields": [
                    {
                        "id": f.id,
                        "field_name": f.field_name,
                        "field_value": f.field_value,
                        "confidence_score": f.confidence_score,
                        "is_manually_corrected": f.is_manually_corrected,
                    }
                    for f in fields
                ],
            }
        ),
        200,
    )


@api_bp.route("/documents/<int:doc_id>/fields", methods=["GET", "PATCH"])
@login_required
def api_document_fields(doc_id: int):
    """Retrieve or manually correct extracted OCR fields for a document."""
    doc = db.session.get(UploadedDocument, doc_id)
    if not doc:
        return jsonify({"error": "Document not found"}), 404
    _, err = _api_authorized_app(doc.application_id)
    if err:
        return err

    if request.method == "GET":
        fields = ExtractedField.query.filter_by(uploaded_document_id=doc.id).order_by(ExtractedField.id.asc()).all()
        return (
            jsonify(
                {
                    "document_id": doc.id,
                    "ocr_status": doc.ocr_status,
                    "fields": [
                        {
                            "id": f.id,
                            "field_name": f.field_name,
                            "field_value": f.field_value,
                            "confidence_score": f.confidence_score,
                            "is_manually_corrected": f.is_manually_corrected,
                        }
                        for f in fields
                    ],
                }
            ),
            200,
        )

    payload = request.get_json(silent=True) or {}
    updates = payload.get("fields", {})
    if not isinstance(updates, dict) or not updates:
        return jsonify({"error": "Provide a non-empty 'fields' dictionary of {field_name: value}"}), 400

    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    changed: list[str] = []
    for fname, fval in updates.items():
        clean_name = str(fname).strip()
        clean_val = str(fval).strip() if fval is not None else None
        ef = ExtractedField.query.filter_by(uploaded_document_id=doc.id, field_name=clean_name).first()
        if ef:
            ef.field_value = clean_val
            ef.is_manually_corrected = True
            ef.confidence_score = 1.0 if clean_val else 0.0
            ef.corrected_by_user_id = current_user.id
            ef.corrected_at = now_utc
        else:
            db.session.add(
                ExtractedField(
                    uploaded_document_id=doc.id,
                    field_name=clean_name,
                    field_value=clean_val,
                    confidence_score=1.0 if clean_val else 0.0,
                    is_manually_corrected=True,
                    corrected_by_user_id=current_user.id,
                    corrected_at=now_utc,
                )
            )
        changed.append(clean_name)

    db.session.commit()
    log_audit_event(
        action="API_OCR_FIELD_CORRECTED",
        entity_type="uploaded_document",
        entity_id=doc.id,
        details={"updated_fields": changed},
    )
    return jsonify({"message": "Fields updated", "updated_fields": changed}), 200


@api_bp.route("/applications/<int:app_id>/validate", methods=["POST"])
@login_required
def api_validate_application(app_id: int):
    """Run deterministic validation, RAG explanations, and n8n workflow dispatch."""
    application, err = _api_authorized_app(app_id)
    if err:
        return err
    summary = execute_validation_and_integrations(
        application,
        triggered_by_user_id=current_user.id,
        ai_provider=current_app.config.get("AI_PROVIDER", "fallback"),
        ai_api_key=current_app.config.get("AI_API_KEY", ""),
        ai_model=current_app.config.get("AI_MODEL", ""),
        n8n_webhook_url=current_app.config.get("N8N_WEBHOOK_URL", ""),
    )
    results = ValidationResult.query.filter_by(application_id=application.id).order_by(ValidationResult.id.asc()).all()
    log_audit_event(
        action="API_VALIDATION_RUN",
        entity_type="application",
        entity_id=application.id,
        details=summary,
    )
    return (
        jsonify(
            {
                "application_id": application.id,
                "validation": summary,
                "results": [
                    {
                        "id": r.id,
                        "rule_code": r.rule_code,
                        "category": r.category,
                        "status": r.status,
                        "message": r.message,
                        "expected_value": r.expected_value,
                        "actual_value": r.actual_value,
                        "guidance": r.guidance,
                        "ai_explanation": r.ai_explanation,
                        "uploaded_document_id": r.uploaded_document_id,
                    }
                    for r in results
                ],
                "correction_checklist": build_correction_checklist(results),
            }
        ),
        200,
    )


@api_bp.route("/applications/<int:app_id>/validation", methods=["GET"])
@login_required
def api_get_validation_results(app_id: int):
    """Retrieve persisted validation results and counts for an application."""
    application, err = _api_authorized_app(app_id)
    if err:
        return err
    results = ValidationResult.query.filter_by(application_id=application.id).order_by(ValidationResult.id.asc()).all()
    counts = {
        "PASS": sum(1 for r in results if r.status == "PASS"),
        "WARNING": sum(1 for r in results if r.status == "WARNING"),
        "ERROR": sum(1 for r in results if r.status == "ERROR"),
    }
    return (
        jsonify(
            {
                "application_id": application.id,
                "overall_validation_status": application.overall_validation_status,
                "counts": counts,
                "results": [
                    {
                        "id": r.id,
                        "rule_code": r.rule_code,
                        "category": r.category,
                        "status": r.status,
                        "message": r.message,
                        "expected_value": r.expected_value,
                        "actual_value": r.actual_value,
                        "guidance": r.guidance,
                        "uploaded_document_id": r.uploaded_document_id,
                    }
                    for r in results
                ],
            }
        ),
        200,
    )


@api_bp.route("/applications/<int:app_id>/checklist", methods=["GET"])
@login_required
def api_get_correction_checklist(app_id: int):
    """Retrieve prioritized correction checklist items (ERROR and WARNING checks)."""
    application, err = _api_authorized_app(app_id)
    if err:
        return err
    results = ValidationResult.query.filter_by(application_id=application.id).order_by(ValidationResult.id.asc()).all()
    return (
        jsonify(
            {
                "application_id": application.id,
                "overall_validation_status": application.overall_validation_status,
                "items": build_correction_checklist(results),
            }
        ),
        200,
    )


@api_bp.route("/applications/<int:app_id>/report", methods=["GET"])
@login_required
def api_validation_report(app_id: int):
    """Return structured validation report JSON for an application."""
    application, err = _api_authorized_app(app_id)
    if err:
        return err
    results = ValidationResult.query.filter_by(application_id=application.id).order_by(ValidationResult.id.asc()).all()
    return (
        jsonify(
            {
                "application": _serialize_application(application),
                "results": [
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
        ),
        200,
    )


@api_bp.route("/admin/requirements", methods=["GET", "POST"])
@login_required
@admin_required
def api_admin_requirements():
    """Admin-only endpoint to inspect or create checklist requirements."""
    if request.method == "GET":
        reqs = DocumentRequirement.query.order_by(DocumentRequirement.id.asc()).all()
        return (
            jsonify(
                {
                    "requirements": [
                        {
                            "id": r.id,
                            "scheme_name": r.scheme_name,
                            "document_type": r.document_type.name,
                            "is_mandatory": r.is_mandatory,
                            "allowed_formats": r.allowed_formats,
                            "max_size_mb": r.max_size_mb,
                        }
                        for r in reqs
                    ]
                }
            ),
            200,
        )

    payload = request.get_json(silent=True) or {}
    scheme_name = str(payload.get("scheme_name", "")).strip()
    doc_type_id = payload.get("document_type_id")
    if not scheme_name or not isinstance(doc_type_id, int) or not db.session.get(DocumentType, doc_type_id):
        return jsonify({"error": "Valid scheme_name and integer document_type_id are required"}), 400

    req = DocumentRequirement(
        scheme_name=scheme_name,
        document_type_id=doc_type_id,
        is_mandatory=bool(payload.get("is_mandatory", True)),
        allowed_formats=str(payload.get("allowed_formats", "pdf,jpg,jpeg,png")).lower(),
        max_size_mb=int(payload.get("max_size_mb", 5)),
        required_fields_json=json.dumps(payload.get("required_fields", [])),
        guidance_text=payload.get("guidance_text"),
    )
    db.session.add(req)
    db.session.commit()
    log_audit_event(
        action="API_REQUIREMENT_CREATED",
        entity_type="document_requirement",
        entity_id=req.id,
        details={"scheme": scheme_name},
    )
    return jsonify({"id": req.id, "scheme_name": req.scheme_name}), 201


@api_bp.route("/assistant/ask", methods=["POST"])
@login_required
def api_assistant_ask():
    """Answer checklist or validation rule questions using grounded RAG retrieval."""
    payload = request.get_json(silent=True) or {}
    question = str(payload.get("question", "")).strip()
    scheme_name = str(payload.get("scheme_name", "State Merit Scholarship 2026")).strip()
    if len(question) < 3:
        return jsonify({"error": "Please provide a question of at least 3 characters."}), 400

    result = answer_checklist_question(
        question=question,
        scheme_name=scheme_name,
        ai_provider=current_app.config.get("AI_PROVIDER", "fallback"),
        ai_api_key=current_app.config.get("AI_API_KEY", ""),
        ai_model=current_app.config.get("AI_MODEL", ""),
    )
    log_audit_event(
        action="RAG_ASSISTANT_QUERIED",
        entity_type="knowledge_base",
        entity_id=scheme_name,
        details={"mode": result["mode"], "citations": [c["source_id"] for c in result["citations"]]},
    )
    return jsonify(result), 200


@api_bp.route("/integrations/n8n/callback", methods=["POST"])
def api_n8n_callback():
    """Receive status/notification callbacks from n8n validation workflow."""
    expected_token = (current_app.config.get("MCP_API_TOKEN") or "").strip()
    provided_token = (request.headers.get("X-FormGuard-Token") or "").strip()
    if not expected_token or not provided_token or not hmac.compare_digest(provided_token, expected_token):
        return jsonify({"error": "Unauthorized callback token"}), 401

    payload = request.get_json(silent=True) or {}
    app_id = payload.get("application_id")
    if not isinstance(app_id, int):
        return jsonify({"error": "Integer application_id is required"}), 400

    application = db.session.get(Application, app_id)
    if not application:
        return jsonify({"error": "Application not found"}), 404

    title = str(payload.get("title") or f"Workflow Update: {application.reference_code}")[:160]
    message = str(payload.get("message") or f"n8n recorded status {application.overall_validation_status}.")
    workflow_exec_id = str(payload.get("workflow_execution_id") or "n8n-exec")

    notif = Notification(
        user_id=application.applicant_id,
        application_id=application.id,
        title=title,
        message=message,
        channel="n8n_webhook",
    )
    db.session.add(notif)
    db.session.commit()

    log_audit_event(
        action="N8N_CALLBACK_RECEIVED",
        entity_type="application",
        entity_id=application.id,
        details={"workflow_execution_id": workflow_exec_id, "notification_id": notif.id},
        user_id=application.applicant_id,
    )
    return jsonify({"message": "Notification recorded", "notification_id": notif.id}), 201


@api_bp.route("/integrations/status", methods=["GET"])
@login_required
def api_integrations_status():
    """Honestly report local vs external status for AI, n8n, OCR, and MCP."""
    tesseract_cmd = current_app.config.get("TESSERACT_CMD", "")
    tesseract_available = bool(
        (tesseract_cmd and Path(tesseract_cmd).is_file()) or shutil.which("tesseract")
    )
    ai_provider = current_app.config.get("AI_PROVIDER", "fallback")
    ai_key_set = bool((current_app.config.get("AI_API_KEY") or "").strip())
    n8n_url_set = bool((current_app.config.get("N8N_WEBHOOK_URL") or "").strip())
    mcp_token_set = bool((current_app.config.get("MCP_API_TOKEN") or "").strip())

    return (
        jsonify(
            {
                "ocr": {
                    "pdf_engine": "PyMuPDF (available)",
                    "tesseract_binary_detected": tesseract_available,
                },
                "ai_assistant": {
                    "configured_provider": ai_provider,
                    "external_credentials_set": ai_key_set,
                    "active_mode": f"llm_{ai_provider}" if (ai_key_set and ai_provider not in ("", "fallback", "offline")) else "deterministic_rag_fallback",
                },
                "n8n": {
                    "webhook_configured": n8n_url_set,
                    "active_mode": "n8n_webhook" if n8n_url_set else "local_fallback",
                },
                "mcp": {
                    "server_module": "mcp_server.server",
                    "token_configured": mcp_token_set,
                },
            }
        ),
        200,
    )


@api_bp.route("/documents/<int:doc_id>/replace", methods=["POST"])
@login_required
def api_replace_document(doc_id: int):
    """Replace an uploaded document via multipart/form-data and re-run OCR."""
    doc = db.session.get(UploadedDocument, doc_id)
    if not doc:
        return jsonify({"error": "Document not found"}), 404
    application, err = _api_authorized_app(doc.application_id)
    if err:
        return err

    file_obj = request.files.get("file")
    req = DocumentRequirement.query.filter_by(
        scheme_name=application.scheme_name,
        document_type_id=doc.document_type_id,
        is_enabled=True,
    ).first()
    allowed_formats = req.allowed_formats if req else "pdf,jpg,jpeg,png"
    max_size_mb = req.max_size_mb if req else 5

    try:
        meta = validate_and_store_upload(
            file_obj,
            current_app.config["UPLOAD_FOLDER"],
            application.id,
            allowed_formats,
            max_size_mb,
        )
    except UploadValidationError as exc:
        return jsonify({"error": str(exc)}), 400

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

    ocr_summary = process_document_ocr(doc, tesseract_cmd=current_app.config.get("TESSERACT_CMD"))
    log_audit_event(
        action="API_DOCUMENT_REPLACED",
        entity_type="uploaded_document",
        entity_id=doc.id,
        details={"application_id": application.id, "filename": doc.original_filename, "ocr": ocr_summary},
    )
    return jsonify({"message": "Document replaced", "document_id": doc.id, "ocr": ocr_summary}), 200


@api_bp.route("/chatbot/history", methods=["GET"])
def api_chatbot_history():
    """Return session chat history, suggested questions, and user's applications for context."""
    if not current_user.is_authenticated:
        return jsonify({"error": "Authentication required"}), 401

    if current_user.is_admin:
        apps = Application.query.order_by(Application.updated_at.desc()).limit(20).all()
    else:
        apps = (
            Application.query.filter_by(applicant_id=current_user.id)
            .order_by(Application.updated_at.desc())
            .all()
        )
    history = session.get("chatbot_history", [])
    return (
        jsonify(
            {
                "history": history,
                "suggested_questions": SUGGESTED_QUESTIONS,
                "applications": [
                    {
                        "id": a.id,
                        "reference_code": a.reference_code,
                        "scheme_name": a.scheme_name,
                        "overall_validation_status": a.overall_validation_status,
                    }
                    for a in apps
                ],
            }
        ),
        200,
    )


@api_bp.route("/chatbot/message", methods=["POST"])
def api_chatbot_message():
    """Process a chatbot message using grounded RAG + application validation context."""
    if not current_user.is_authenticated:
        return jsonify({"error": "Authentication required"}), 401

    payload = request.get_json(silent=True) or {}
    raw_message = str(payload.get("message", "")).strip()
    if not raw_message:
        return jsonify({"error": "Message cannot be empty."}), 400
    if len(raw_message) > 1000:
        return jsonify({"error": "Message exceeds maximum length of 1000 characters."}), 400

    app_id_raw = payload.get("application_id")
    application_id: int | None = None
    if app_id_raw not in (None, ""):
        try:
            application_id = int(app_id_raw)
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid application_id"}), 400

    scheme_name = str(payload.get("scheme_name", "")).strip() or None

    try:
        result = answer_chatbot_query(
            message=raw_message,
            user=current_user,
            application_id=application_id,
            scheme_name=scheme_name,
            ai_provider=current_app.config.get("AI_PROVIDER", "fallback"),
            ai_api_key=current_app.config.get("AI_API_KEY", ""),
            ai_model=current_app.config.get("AI_MODEL", ""),
        )
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    except PermissionError as exc:
        return jsonify({"error": str(exc)}), 403

    history = list(session.get("chatbot_history", []))
    now_iso = datetime.now(timezone.utc).isoformat()
    history.append({"role": "user", "text": raw_message, "timestamp": now_iso})
    history.append(
        {
            "role": "assistant",
            "text": result["reply"],
            "citations": [c["source_id"] for c in result["citations"]],
            "found": result["found"],
            "mode": result["mode"],
            "timestamp": now_iso,
        }
    )
    session["chatbot_history"] = history[-30:]

    log_audit_event(
        action="CHATBOT_QUERIED",
        entity_type="chatbot",
        entity_id=result["application_context"]["id"] if result["application_context"] else "general",
        details={"found": result["found"], "citations": [c["source_id"] for c in result["citations"]]},
    )

    return jsonify({**result, "history": session["chatbot_history"]}), 200


@api_bp.route("/chatbot/clear", methods=["POST"])
def api_chatbot_clear():
    """Clear current session's chatbot conversation history."""
    if not current_user.is_authenticated:
        return jsonify({"error": "Authentication required"}), 401
    session["chatbot_history"] = []
    return jsonify({"message": "Chat history cleared"}), 200
