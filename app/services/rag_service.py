"""Grounded RAG checklist & chatbot service with application-aware explanations.

Retrieves relevant passages from:
1. Curated rules & FAQs (`knowledge_base/scholarship_rules.json`).
2. Live enabled admin-configured `DocumentRequirement` rows in SQLAlchemy/MySQL.

When an authenticated user asks about their application, verifies strict ownership
and grounds the explanation in real persisted `ValidationResult` records and
enabled checklist requirements. Never invents values or claims authenticity.
"""

import json
import math
import re
from collections import Counter
from pathlib import Path

import requests

from app.extensions import db
from app.models import Application, DocumentRequirement, UploadedDocument, User, ValidationResult

KB_PATH = Path(__file__).resolve().parent.parent.parent / "knowledge_base" / "scholarship_rules.json"
TOKEN_RE = re.compile(r"[a-z0-9_]+")
MIN_RELEVANCE_SCORE = 0.08
STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "could", "did", "do",
    "does", "for", "from", "how", "i", "in", "is", "it", "me", "my", "of", "on",
    "or", "please", "tell", "that", "the", "this", "to", "was", "what", "when",
    "where", "which", "who", "why", "will", "with", "you", "your", "about",
}

SUGGESTED_QUESTIONS = [
    "Which documents are required for my application?",
    "Why was my document rejected?",
    "How can I fix my application errors?",
    "What does OCR mean?",
    "Why is my certificate date showing a warning?",
    "How do I complete my application?",
]


def _tokenize(text: str) -> list[str]:
    """Tokenize text into normalized lowercase terms, excluding common stopwords."""
    return [t for t in TOKEN_RE.findall((text or "").lower()) if t not in STOPWORDS]


def load_knowledge_corpus(scheme_name: str | None = None) -> list[dict]:
    """Load static JSON rules plus enabled admin-configured DocumentRequirement records."""
    corpus: list[dict] = []

    if KB_PATH.is_file():
        try:
            raw_items = json.loads(KB_PATH.read_text(encoding="utf-8"))
            for item in raw_items:
                item_scheme = item.get("scheme", "All Schemes")
                if scheme_name and item_scheme not in ("All Schemes", scheme_name):
                    continue
                corpus.append(
                    {
                        "source_id": item["rule_id"],
                        "title": item["title"],
                        "category": item.get("category", "Rule"),
                        "scheme": item_scheme,
                        "content": item["content"],
                        "search_text": f"{item['title']} {item['content']} {' '.join(item.get('keywords', []))}",
                    }
                )
        except (OSError, json.JSONDecodeError):
            pass

    try:
        req_query = DocumentRequirement.query.filter_by(is_enabled=True)
        if scheme_name:
            req_query = req_query.filter_by(scheme_name=scheme_name)
        for req in req_query.all():
            req_fields = json.loads(req.required_fields_json or "[]")
            mand_label = "Mandatory" if req.is_mandatory else "Optional"
            content = (
                f"{req.document_type.name} is {mand_label} for {req.scheme_name}. "
                f"Allowed formats: {req.allowed_formats.upper()}. Max size: {req.max_size_mb} MB. "
                f"Required OCR fields: {', '.join(req_fields) if req_fields else 'None'}. "
                f"{req.guidance_text or ''}"
            ).strip()
            corpus.append(
                {
                    "source_id": f"DB-REQ-{req.id}",
                    "title": f"{req.scheme_name} — {req.document_type.name} Requirement",
                    "category": "Configured Requirement",
                    "scheme": req.scheme_name,
                    "content": content,
                    "search_text": f"{req.document_type.name} {req.document_type.code} {content}",
                }
            )
    except Exception:
        pass

    return corpus


def retrieve_relevant_passages(
    query: str,
    scheme_name: str | None = None,
    top_k: int = 3,
    min_score: float = MIN_RELEVANCE_SCORE,
) -> list[dict]:
    """Rank knowledge base passages using TF-IDF cosine similarity."""
    corpus = load_knowledge_corpus(scheme_name=scheme_name)
    if not corpus or not query.strip():
        return []

    doc_tokens = [_tokenize(doc["search_text"]) for doc in corpus]
    query_tokens = _tokenize(query)
    if not query_tokens:
        return []

    num_docs = len(corpus)
    df: Counter = Counter()
    for tokens in doc_tokens:
        df.update(set(tokens))

    def _idf(term: str) -> float:
        return math.log((1 + num_docs) / (1 + df[term])) + 1.0

    def _tfidf_vec(tokens: list[str]) -> dict[str, float]:
        tf = Counter(tokens)
        total = max(len(tokens), 1)
        return {term: (count / total) * _idf(term) for term, count in tf.items()}

    q_vec = _tfidf_vec(query_tokens)
    q_norm = math.sqrt(sum(v * v for v in q_vec.values())) or 1.0

    scored: list[tuple[float, dict]] = []
    for doc, tokens in zip(corpus, doc_tokens):
        d_vec = _tfidf_vec(tokens)
        d_norm = math.sqrt(sum(v * v for v in d_vec.values())) or 1.0
        dot = sum(q_vec.get(term, 0.0) * val for term, val in d_vec.items())
        sim = dot / (q_norm * d_norm)
        if sim >= min_score:
            scored.append(
                (
                    sim,
                    {
                        "source_id": doc["source_id"],
                        "title": doc["title"],
                        "category": doc["category"],
                        "content": doc["content"],
                        "score": round(sim, 4),
                    },
                )
            )

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in scored[:top_k]]


def _call_external_llm(prompt: str, provider: str, api_key: str, model: str) -> str | None:
    """Optional external LLM enhancement; returns None if unavailable or unconfigured."""
    if not api_key or provider in ("", "fallback", "offline"):
        return None
    try:
        if provider == "openai":
            resp = requests.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": model or "gpt-4o-mini",
                    "messages": [
                        {
                            "role": "system",
                            "content": (
                                "You are FormGuard AI Assistant. Explain deterministic validation "
                                "results using ONLY the provided facts and cited rule passages. Never invent "
                                "missing values and never claim to verify document authenticity."
                            ),
                        },
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.1,
                    "max_tokens": 300,
                },
                timeout=6,
            )
            if resp.status_code == 200:
                return resp.json()["choices"][0]["message"]["content"].strip()
    except Exception:
        return None
    return None


def explain_validation_finding(
    finding: ValidationResult,
    scheme_name: str,
    ai_provider: str = "fallback",
    ai_api_key: str = "",
    ai_model: str = "",
) -> dict:
    """Generate a grounded, rule-cited explanation for a single ValidationResult."""
    query = f"{finding.rule_code} {finding.category} {finding.message} {finding.guidance or ''}"
    passages = retrieve_relevant_passages(query, scheme_name=scheme_name, top_k=2, min_score=0.05)

    citations = [f"[{p['source_id']}: {p['title']}]" for p in passages]
    evidence_note = ""
    if finding.expected_value or finding.actual_value:
        evidence_note = (
            f" Compared values -> Expected: '{finding.expected_value or 'N/A'}' | "
            f"Observed: '{finding.actual_value or 'N/A'}'."
        )

    prompt = (
        f"Finding ({finding.status}): {finding.message}\n"
        f"Expected: {finding.expected_value}\nObserved: {finding.actual_value}\n"
        f"Guidance: {finding.guidance}\n"
        f"Retrieved Rules:\n"
        + "\n".join(f"- [{p['source_id']}] {p['content']}" for p in passages)
    )
    llm_text = _call_external_llm(prompt, ai_provider, ai_api_key, ai_model)

    if llm_text:
        mode = f"llm_{ai_provider}"
        explanation = llm_text
    else:
        mode = "deterministic_rag_fallback"
        rule_summary = passages[0]["content"] if passages else (finding.guidance or "")
        citation_str = " ".join(citations) if citations else "[Deterministic Rule Engine]"
        explanation = (
            f"{finding.message}{evidence_note} "
            f"Recommended action: {finding.guidance or 'Review and correct before submission.'} "
            f"Rule basis: {rule_summary} (Sources: {citation_str})"
        )

    return {
        "mode": mode,
        "explanation": explanation,
        "citations": passages,
    }


def answer_checklist_question(
    question: str,
    scheme_name: str = "State Merit Scholarship 2026",
    ai_provider: str = "fallback",
    ai_api_key: str = "",
    ai_model: str = "",
) -> dict:
    """Answer a general checklist or rule question using grounded RAG retrieval."""
    passages = retrieve_relevant_passages(question, scheme_name=scheme_name, top_k=3)
    if not passages:
        return {
            "mode": "deterministic_rag_fallback",
            "found": False,
            "answer": (
                "I could not find information about that in the FormGuard AI knowledge base. "
                "Please ask about required documents, upload format rules, OCR extraction, "
                "validation errors, or correction steps."
            ),
            "citations": [],
        }

    prompt = (
        f"Question: {question}\nScheme: {scheme_name}\nRetrieved Passages:\n"
        + "\n".join(f"- [{p['source_id']}] {p['title']}: {p['content']}" for p in passages)
    )
    llm_text = _call_external_llm(prompt, ai_provider, ai_api_key, ai_model)

    if llm_text:
        return {"mode": f"llm_{ai_provider}", "found": True, "answer": llm_text, "citations": passages}

    summary_lines = [f"- [{p['source_id']}] {p['title']}: {p['content']}" for p in passages]
    return {
        "mode": "deterministic_rag_fallback",
        "found": True,
        "answer": "Based on the configured FormGuard AI rules:\n" + "\n".join(summary_lines),
        "citations": passages,
    }


def _build_application_specific_notes(application: Application, question: str) -> tuple[list[str], list[dict]]:
    """Build grounded explanations from an application's actual requirements & validation results."""
    q_lower = question.lower()
    notes: list[str] = []
    pseudo_citations: list[dict] = []

    reqs = (
        DocumentRequirement.query.filter_by(scheme_name=application.scheme_name, is_enabled=True)
        .order_by(DocumentRequirement.is_mandatory.desc(), DocumentRequirement.id.asc())
        .all()
    )
    uploaded_docs = UploadedDocument.query.filter_by(application_id=application.id).all()
    uploaded_type_ids = {d.document_type_id for d in uploaded_docs}

    if any(w in q_lower for w in ("required", "which document", "documents", "checklist", "missing", "complete")):
        missing_mandatory = [r.document_type.name for r in reqs if r.is_mandatory and r.document_type_id not in uploaded_type_ids]
        req_summary = ", ".join(
            f"{r.document_type.name} ({'Mandatory' if r.is_mandatory else 'Optional'}: {r.allowed_formats.upper()}, <= {r.max_size_mb} MB)"
            for r in reqs
        )
        if reqs:
            notes.append(f"For application {application.reference_code} ({application.scheme_name}), active documents are: {req_summary}.")
            for r in reqs:
                pseudo_citations.append(
                    {
                        "source_id": f"DB-REQ-{r.id}",
                        "title": f"{r.scheme_name} — {r.document_type.name}",
                        "category": "Configured Requirement",
                        "content": r.guidance_text or f"{r.allowed_formats.upper()} up to {r.max_size_mb} MB.",
                    }
                )
        if missing_mandatory:
            notes.append(f"Currently missing mandatory document(s): {', '.join(missing_mandatory)}.")

    findings = ValidationResult.query.filter_by(application_id=application.id).order_by(ValidationResult.id.asc()).all()
    actionable = [f for f in findings if f.status in ("ERROR", "WARNING")]

    # Filter findings to those relevant to the question if specific keywords appear, otherwise summarize top issues
    relevant = actionable
    if "date" in q_lower:
        date_hits = [f for f in actionable if "DATE" in f.rule_code or "date" in f.message.lower()]
        if date_hits:
            relevant = date_hits
    elif "name" in q_lower:
        name_hits = [f for f in actionable if "NAME" in f.rule_code or "name" in f.message.lower()]
        if name_hits:
            relevant = name_hits
    elif "ocr" in q_lower or "confidence" in q_lower:
        ocr_hits = [f for f in actionable if "OCR" in f.rule_code or "ocr" in f.message.lower()]
        if ocr_hits:
            relevant = ocr_hits
    elif "marksheet" in q_lower:
        mk_hits = [f for f in actionable if "MARKSHEET" in f.rule_code or "marksheet" in f.message.lower()]
        if mk_hits:
            relevant = mk_hits

    if relevant and any(
        w in q_lower
        for w in ("error", "warning", "fix", "issue", "problem", "date", "name", "ocr", "missing", "marksheet", "application", "status", "complete")
    ):
        notes.append(f"Current validation findings for {application.reference_code} ({application.overall_validation_status}):")
        for f in relevant[:5]:
            doc_label = f.uploaded_document.document_type.name if f.uploaded_document else "Application / Checklist"
            evidence = ""
            if f.expected_value or f.actual_value:
                evidence = f" (Expected: {f.expected_value or '—'} | Detected: {f.actual_value or '—'})"
            notes.append(f"- [{f.status}] {doc_label}: {f.message}{evidence} Next step: {f.guidance or 'Review and update.'}")
    elif findings and not actionable and any(w in q_lower for w in ("error", "fix", "status", "application", "complete")):
        notes.append(f"Application {application.reference_code} has passed all validation checks ({application.overall_validation_status}) with 0 errors or warnings.")

    return notes, pseudo_citations


def answer_chatbot_query(
    message: str,
    user: User,
    application_id: int | None = None,
    scheme_name: str | None = None,
    ai_provider: str = "fallback",
    ai_api_key: str = "",
    ai_model: str = "",
) -> dict:
    """Answer an authenticated user's chatbot question with strict ownership checks and RAG."""
    target_app: Application | None = None

    if application_id is not None:
        target_app = db.session.get(Application, application_id)
        if not target_app:
            raise LookupError("Application not found.")
        if not (user.is_admin or target_app.applicant_id == user.id):
            raise PermissionError("You do not have permission to access this application.")
    else:
        # Infer user's own most recent application only when they ask about "my" application/errors/documents
        lower_msg = message.lower()
        personal_triggers = ("my application", "my error", "my document", "my certificate", "my status", "my form", "which documents are required")
        if any(t in lower_msg for t in personal_triggers) and not user.is_admin:
            target_app = (
                Application.query.filter_by(applicant_id=user.id)
                .order_by(Application.updated_at.desc())
                .first()
            )

    effective_scheme = target_app.scheme_name if target_app else (scheme_name or "State Merit Scholarship 2026")
    passages = retrieve_relevant_passages(message, scheme_name=effective_scheme, top_k=3)

    app_notes: list[str] = []
    app_citations: list[dict] = []
    if target_app is not None:
        app_notes, app_citations = _build_application_specific_notes(target_app, message)

    # Merge & deduplicate citations
    seen_ids = set()
    merged_citations: list[dict] = []
    for item in passages + app_citations:
        if item["source_id"] not in seen_ids:
            seen_ids.add(item["source_id"])
            merged_citations.append(item)

    if not passages and not app_notes:
        return {
            "mode": "deterministic_rag_fallback",
            "found": False,
            "reply": (
                "I could not find information about that in the FormGuard AI knowledge base. "
                "I can help with document requirements, upload format errors, OCR extraction, "
                "validation discrepancies, and correction steps."
            ),
            "citations": [],
            "application_context": (
                {
                    "id": target_app.id,
                    "reference_code": target_app.reference_code,
                    "overall_validation_status": target_app.overall_validation_status,
                }
                if target_app
                else None
            ),
        }

    # Compose grounded answer
    parts: list[str] = []
    if app_notes:
        parts.append("\n".join(app_notes))
    if passages:
        rule_lines = [f"- [{p['source_id']}] {p['title']}: {p['content']}" for p in passages]
        parts.append("Relevant verification rules:\n" + "\n".join(rule_lines))

    grounded_draft = "\n\n".join(parts)
    llm_prompt = (
        f"User question: {message}\n"
        f"Grounded context (do NOT invent anything beyond these facts):\n{grounded_draft}"
    )
    llm_text = _call_external_llm(llm_prompt, ai_provider, ai_api_key, ai_model)

    return {
        "mode": f"llm_{ai_provider}" if llm_text else "deterministic_rag_fallback",
        "found": True,
        "reply": llm_text or grounded_draft,
        "citations": merged_citations[:4],
        "application_context": (
            {
                "id": target_app.id,
                "reference_code": target_app.reference_code,
                "overall_validation_status": target_app.overall_validation_status,
            }
            if target_app
            else None
        ),
    }
