# FormGuard AI — System Architecture

**FormGuard AI – Find Errors Before Applications Are Submitted** is a modular Flask e-governance pre-submission verification platform.

## Component Architecture Diagram

```mermaid
flowchart TB
    subgraph Client["Presentation Layer (Bootstrap 5, HTML5, CSS3, JS)"]
        UI_Auth["Login & Registration"]
        UI_App["Applicant Dashboard, Create Form, Upload + Preview, OCR Review"]
        UI_Chat["Floating AI Chatbot Widget (Session History + Suggested Questions)"]
        UI_Val["Validation Results, Correction Checklist, PDF & JSON Reports"]
        UI_Admin["Admin Dashboard, Checklist Enable/Disable Config, Audit Logs"]
    end

    subgraph App["Flask Application Core (Python 3.13)"]
        Auth["Flask-Login + PBKDF2-SHA256 + RBAC Decorators"]
        WebRoutes["Web Blueprints (main, auth, applications, admin)"]
        RestAPI["REST API v1 (/api/v1/*)"]
        UploadSvc["Upload Security Service (Extension, Size, Magic Bytes, SHA-256)"]
        OCRSvc["OCR Service (PyMuPDF + Pillow + Tesseract)"]
        ValSvc["Deterministic Validation Engine"]
        RAGSvc["Grounded RAG Assistant (TF-IDF + Rules KB + Optional LLM Fallback)"]
        N8nSvc["n8n Webhook Dispatcher (with Local Fallback)"]
        MCPSvc["Permission-Checked MCP Tool Layer"]
    end

    subgraph Storage["Data & Knowledge Layer"]
        MySQL[("MySQL 8.0 / SQLAlchemy ORM (9 Normalized Tables)")]
        Files["Protected Local Upload Directory (UUID Filenames)"]
        RulesKB["Curated Scholarship Rules JSON + Live DB Requirements"]
    end

    subgraph External["Automation & Agent Clients"]
        n8n["n8n Automation Server"]
        MCP["MCP Server (stdio via mcp 2.x MCPServer)"]
        OpenClaw["OpenClaw Agent Client"]
    end

    Client --> WebRoutes
    Client --> RestAPI
    WebRoutes & RestAPI --> Auth
    WebRoutes & RestAPI --> UploadSvc
    WebRoutes & RestAPI --> ValSvc
    RestAPI --> RAGSvc
    UploadSvc --> Files
    UploadSvc --> OCRSvc
    OCRSvc --> MySQL
    ValSvc --> MySQL
    ValSvc --> RAGSvc
    RAGSvc --> RulesKB
    ValSvc --> N8nSvc
    N8nSvc -- "Webhook POST / Fallback" --> n8n
    n8n -- "Signed Callback" --> RestAPI
    OpenClaw -- "MCP stdio" --> MCP
    MCP --> MCPSvc
    MCPSvc --> ValSvc
    MCPSvc --> RAGSvc
    MCPSvc --> MySQL
```

## Validation & Verification Data Flow

```mermaid
sequenceDiagram
    actor Applicant
    participant Web as Flask App
    participant Upload as Upload & OCR Pipeline
    participant Val as Validation Engine
    participant RAG as Grounded RAG
    participant DB as MySQL / SQLAlchemy
    participant n8n as n8n / Local Fallback

    Applicant->>Web: Submit Application + Upload PDF/JPG/PNG
    Web->>Upload: Verify extension, size, magic-byte MIME
    Upload->>DB: Store UploadedDocument metadata + SHA-256
    Upload->>Upload: Extract text (PyMuPDF / Pillow+Tesseract)
    Upload->>DB: Save ExtractedField + confidence score
    Applicant->>Web: Review/correct uncertain OCR fields
    Applicant->>Web: Trigger Pre-Submission Check
    Web->>Val: Evaluate against admin DocumentRequirements
    Val->>RAG: Retrieve rule citations for ERROR/WARNING items
    Val->>DB: Persist ValidationResult + Notification
    Val->>n8n: Dispatch validation_completed webhook (or record fallback)
    Web-->>Applicant: Display PASS / WARNING / ERROR + Correction Checklist
```
