# AI Usage Log — FormGuard AI

**Project:** FormGuard AI – Find Errors Before Applications Are Submitted  
**Program:** JD CAP Winter School 2026 — Annexure A, Activity 1  

This log documents where AI engineering tools were used during development and inside the application itself, alongside human verification and academic accountability.

---

## 1. AI Assistance During Software Development

| Phase | How AI Assistance Was Used | Student Verification & Review |
|---|---|---|
| **Phase 1 (Foundation & Schema)** | Assisted in structuring the Flask app factory, 9-table MySQL DDL (`database/schema.sql`), SQLAlchemy ORM models, and PBKDF2 password hashing flows. | Reviewed all foreign keys, cascade rules, `InnoDB` indexes, and verified idempotent seeding and RBAC tests with `pytest`. |
| **Phase 2 (Frontend & Upload Security)** | Generated Bootstrap 5 navy/blue/white templates, loading/empty states, and magic-byte MIME validation helpers. | Tested spoofed file rejection (`.pdf` containing plain text), disallowed formats, and cross-applicant `403` isolation. |
| **Phase 3 (OCR Pipeline)** | Drafted `PyMuPDF` + `Pillow` + `pytesseract` extraction logic, regex field parsers, and the manual correction UI. | Built purely synthetic sample documents (`scripts/generate_sample_docs.py`), fixed multi-label line parsing bugs, and tested missing-Tesseract graceful fallback. |
| **Phase 4 (Validation Engine)** | Helped structure deterministic rule checks, date sanity rules, and two-value evidence comparisons. | Verified that low-confidence (`<70%`) OCR triggers `WARNING` (manual review) and never auto-rejects applications. |
| **Phase 5 (RAG, n8n, MCP, OpenClaw)** | Drafted TF-IDF RAG retrieval, n8n workflow JSON, `mcp` v2 `MCPServer` wrapper, and OpenClaw configuration. | Adapted `FastMCP` to `mcp` 2.x `MCPServer`, fixed non-HTTP `log_audit_event` context bug, and verified token + ownership checks. |
| **Phase 6–7 (Testing, CI & Docs)** | Generated additional edge-case tests, GitHub Actions CI YAML, Dockerfile/compose, and documentation drafts. | Executed the full `pytest -v` suite after edits and verified every file path, endpoint, and limitation matches actual code. |
| **Enhancement Phase (AI Chatbot, Dashboards, PDF Report & Security)** | Assisted in building the floating AI Chatbot UI (`chatbot.js`), application-specific RAG notes, `is_enabled` requirement toggle, PyMuPDF PDF report generator, document replacement endpoint, and session CSRF validator. | Reviewed all ownership checks, filtered TF-IDF stopwords to prevent false-positive unknown-question matches, verified zero academic branding on website pages, and ran all 28 automated tests. |

---

## 2. Runtime AI Boundaries Inside FormGuard AI

1. **Deterministic Decisions First:** Missing documents, format/size violations, and name/date mismatches are computed deterministically by Python rules in `app/services/validation_service.py` — **not** delegated to an LLM.
2. **Grounded Explanations Only:** `app/services/rag_service.py` retrieves passages from `knowledge_base/scholarship_rules.json` and `DocumentRequirement` database rows and cites source IDs (`RULE-*`, `DB-REQ-*`).
3. **No Authenticity Claims:** The system never uses AI or OCR to decide whether a certificate or marksheet is legally authentic or forged.
4. **Offline Fallback:** When `AI_API_KEY` or `N8N_WEBHOOK_URL` is absent, FormGuard AI operates transparently in deterministic local fallback mode without faking external connectivity.
