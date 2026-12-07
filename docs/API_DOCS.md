# FormGuard AI — REST API v1 Documentation

Base URL: `/api/v1`  
Authentication: Session cookie established via `POST /api/v1/auth/login` (or `X-FormGuard-Token` header for n8n webhook callbacks).

---

## 1. Health & Integration Status

### `GET /api/v1/health`
Check Flask service and database connectivity.
- **Auth:** Public
- **200 Response:**
```json
{
  "service": "FormGuard AI",
  "status": "healthy",
  "database": { "connected": true, "dialect": "mysql" }
}
```

### `GET /api/v1/integrations/status`
Reports whether external integrations (Tesseract OCR binary, external AI API, n8n webhook, MCP token) are configured or operating in local fallback mode.
- **Auth:** `@login_required`
- **200 Response:** JSON object with `ocr`, `ai_assistant`, `n8n`, and `mcp` status blocks.

---

## 2. Authentication

### `POST /api/v1/auth/register`
Register a new applicant account (`role` is always forced to `applicant`).
- **Body:** `{ "full_name": "...", "email": "...", "phone": "...", "password": "..." }`
- **Status Codes:** `201 Created`, `400 Validation failed`, `409 Email already registered`

### `POST /api/v1/auth/login`
Authenticate user and start session.
- **Body:** `{ "email": "...", "password": "..." }`
- **Status Codes:** `200 OK`, `401 Invalid credentials`, `403 Deactivated`

### `POST /api/v1/auth/logout`
Sign out current session (`200 OK`).

### `GET /api/v1/auth/me`
Return current authenticated user profile (`200 OK` or `401`).

---

## 3. Checklist & Applications

### `GET /api/v1/checklist?scheme=State+Merit+Scholarship+2026`
Retrieve admin-configured required/optional document rules (`200 OK`).

### `GET /api/v1/applications` & `POST /api/v1/applications`
- `GET`: Returns applications owned by the applicant (or all applications for admin).
- `POST` (applicant only): Creates an application.
  - **Body:** `{ "scheme_name": "...", "applicant_name_entered": "...", "applicant_dob_entered": "YYYY-MM-DD", "declared_income": 180000, "certificate_date_entered": "YYYY-MM-DD" }`
  - **Status Codes:** `201 Created`, `400 Bad Request`, `403 Forbidden`

### `GET /api/v1/applications/<app_id>`
Retrieve application metadata and uploaded document summaries (`200 OK`, `403`, `404`).

---

## 4. Secure Upload, OCR & Manual Correction

### `POST /api/v1/applications/<app_id>/documents`
Upload a supporting file (`multipart/form-data` with `document_type_id` and `file`). Runs extension, size, and magic-byte MIME validation followed by automatic OCR extraction.
- **Status Codes:** `201 Created`, `400 Invalid file/format/size`, `403`, `404`

### `POST /api/v1/documents/<doc_id>/ocr`
Run or re-run OCR extraction on an uploaded document (`200 OK`, `403`, `404`).

### `POST /api/v1/documents/<doc_id>/replace`
Replace an uploaded document via `multipart/form-data` (`file`), validate MIME/size, remove the previous file, clear stale fields, and re-run OCR (`200 OK`, `400`, `403`, `404`).

### `GET /api/v1/documents/<doc_id>/fields` & `PATCH /api/v1/documents/<doc_id>/fields`
- `GET`: Returns extracted fields with `confidence_score` and `is_manually_corrected`.
- `PATCH`: Manually corrects or adds extracted fields (`{ "fields": { "applicant_name": "...", "issue_date": "YYYY-MM-DD" } }`) and logs `API_OCR_FIELD_CORRECTED`.

---

## 5. Validation, Checklist, Reports & AI Assistant

### `POST /api/v1/applications/<app_id>/validate`
Runs the deterministic validation engine, attaches grounded RAG explanations to `ERROR`/`WARNING` findings, persists `ValidationResult` records, and triggers the n8n webhook (or local fallback).
- **Status Codes:** `200 OK`, `403`, `404`

### `GET /api/v1/applications/<app_id>/validation`
Retrieve persisted validation results and `PASS`/`WARNING`/`ERROR` counts (`200 OK`).

### `GET /api/v1/applications/<app_id>/checklist`
Retrieve prioritized correction checklist items (`ERROR` first, then `WARNING`) (`200 OK`).

### `GET /api/v1/applications/<app_id>/report`
Retrieve structured JSON pre-submission validation report (`200 OK`).

### `POST /api/v1/assistant/ask`
Query the grounded RAG checklist assistant (`{ "question": "...", "scheme_name": "..." }`) (`200 OK`, `400`).

### `POST /api/v1/chatbot/message`
Send a message to the interactive FormGuard AI Assistant (`{ "message": "...", "application_id": optional_int }`). Enforces `@login_required` + application ownership (`403` on unauthorized `application_id`), retrieves grounded RAG rule citations and application-specific validation findings, maintains `session["chatbot_history"]`, and returns `{ "reply", "citations", "found", "mode", "application_context", "history" }` (`200 OK`, `400`, `401`, `403`, `404`).

### `GET /api/v1/chatbot/history`
Retrieve current session chat history, the 6 suggested questions, and the authenticated user's applications list (`200 OK`, `401`).

### `POST /api/v1/chatbot/clear`
Clear current session chatbot history (`200 OK`, `401`).

---

## 6. Admin & Webhook Integrations

### `GET /api/v1/admin/requirements` & `POST /api/v1/admin/requirements`
Admin-only (`@admin_required`) inspection and creation of scheme document requirements (`200`, `201`, `400`, `403`).

### `POST /api/v1/integrations/n8n/callback`
Authenticated webhook callback (`X-FormGuard-Token` matching `MCP_API_TOKEN`) allowing n8n workflows to record notification status (`201 Created`, `401 Unauthorized`, `400`, `404`).
