# FormGuard AI — Smart Document Verification & Application Assistance

FormGuard AI is an AI-assisted pre-submission document verification platform. Applicants enter application details and upload supporting documents (PDF, JPG, PNG); FormGuard AI checks completeness against administrator-configured checklists, validates file formats/sizes/magic-byte signatures, extracts key fields via PyMuPDF and Tesseract OCR, detects name, date, and income inconsistencies, and provides an interactive RAG-powered AI Assistant **before** official submission.

> **Important Scope Disclaimer:** FormGuard AI checks completeness, format compliance, and cross-document consistency only. It **never** claims to verify legal document authenticity or certify that any document is genuine, and it **never** automatically rejects an application based on uncertain OCR output.

---

## Key Capabilities

- **Authentication, CSRF & Role-Based Access Control:** Flask-Login sessions, Werkzeug `pbkdf2:sha256` password hashing, session-backed CSRF protection on HTML forms, and strict `@applicant_required` / `@admin_required` + per-application ownership enforcement.
- **Configurable Document Checklists (Admin):** Admins manage document types and scheme requirements (`is_mandatory`, `is_enabled` enable/disable toggle, allowed formats, max size MB, required OCR fields, and applicant guidance).
- **Secure Multi-File Upload & Replacement:** Enforces extension allowlists, file size limits, non-empty checks, magic-byte MIME verification (`%PDF-`, JPEG, PNG), pre-submission client previews, in-place document replacement, UUID filenames, and SHA-256 checksums.
- **OCR Extraction & Manual Review:** Native PDF text extraction via **PyMuPDF**, image preprocessing via **Pillow**, and **Tesseract OCR** (`pytesseract`) with per-word confidence indicators and an editable manual review/correction UI.
- **Deterministic Validation Engine & Reports:** Produces clear `PASS`, `WARNING`, and `ERROR` checks with side-by-side two-value evidence (`Expected` vs. `Observed`), prioritized correction checklists, printable HTML reports, and downloadable **PDF** & **JSON** reports.
- **Interactive AI Chatbot & Grounded RAG:** Floating bottom-right chatbot widget connected to `/api/v1/chatbot/*` with session history, 6 suggested questions, application-specific validation explanations, TF-IDF retrieval over `knowledge_base/scholarship_rules.json` + live enabled DB requirements, rule citations, and honest out-of-scope fallback.
- **n8n Automation & MCP / OpenClaw Integration:** Triggers `validation_completed` webhook to n8n (with transparent local fallback) and exposes 4 permission-checked tools via an official `mcp` v2 `MCPServer` (`mcp_server/server.py`) configured for OpenClaw (`integrations/openclaw/openclaw.mcp.json`).
- **Audit Logging & Notifications:** Tracks user logins, uploads, OCR corrections, checklist changes, validation runs, and integration events in `audit_logs` and `notifications`.

---

## Tech Stack

| Layer | Technology |
|---|---|
| **Backend** | Python 3.13, Flask 3.1, Flask-Login, SQLAlchemy 2.x, Flask-Migrate |
| **Frontend** | HTML5, CSS3, Bootstrap 5, Bootstrap Icons, Vanilla JavaScript |
| **Database** | MySQL 8.0 (`PyMySQL`, 9 normalized tables in `database/schema.sql`) + SQLite fallback for isolated tests |
| **OCR & Docs** | PyMuPDF (`pymupdf`), Pillow, `pytesseract` (Tesseract OCR) |
| **AI / Automation / Agent** | TF-IDF RAG (`app/services/rag_service.py`), n8n webhook + workflow JSON, MCP (`mcp` SDK), OpenClaw config |
| **DevOps & CI** | pytest (28 automated tests), GitHub Actions (`.github/workflows/ci.yml`), Docker & Docker Compose |

---

## Quick Start on Windows (PowerShell)

```powershell
cd C:\Users\HP\Desktop\FormGuard-AI
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python -m flask --app run.py init-db
python -m flask --app run.py seed-db
python scripts/generate_sample_docs.py
python -m pytest -v
python run.py
```

Open `http://127.0.0.1:5000` and test with seeded local accounts:
- **Applicant:** `applicant@formguard.local` / `Applicant@12345`
- **Admin:** `admin@formguard.local` / `Admin@12345`

---

## Project Documentation

- [System Architecture & Sequence Diagrams](docs/ARCHITECTURE.md)
- [Normalized ER Diagram (9 Tables)](docs/ER_DIAGRAM.md)
- [REST API v1 Documentation](docs/API_DOCS.md)
- [Database, Windows, Docker, n8n & OpenClaw Setup Guide](docs/DEPLOYMENT_AND_SETUP.md)
- [Automated Test Report & Evidence](docs/TEST_REPORT.md)
- [Project Limitations & Scope Boundaries](docs/LIMITATIONS.md)
- [AI Usage Log](AI_USAGE_LOG.md)
- [OpenClaw Integration Guide](integrations/openclaw/README.md)
