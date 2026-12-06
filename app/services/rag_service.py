"""Grounded RAG checklist explanation service with deterministic offline fallback.

Retrieves relevant passages from:
1. Static curated scholarship rules & FAQs (`knowledge_base/scholarship_rules.json`).
2. Live admin-configured `DocumentRequirement` rows in SQLAlchemy/MySQL.

Uses pure-Python TF-IDF cosine similarity for deterministic, transparent retrieval.
If external LLM credentials (`AI_PROVIDER` + `AI_API_KEY`) are configured, optionally
enhances natural-language phrasing while strictly forbidding invented values or
authenticity claims. Falls back cleanly offline if credentials are absent or unreachable.
"""

import json
import math
import re
from collections import Counter
from pathlib import Path

import requests

from app.models import DocumentRequirement, ValidationResult

KB_PATH = Path(__file__).resolve().parent.parent.parent / "knowledge_base" / "scholarship_rules.json"
TOKEN_RE = re.compile(r"[a-z0-9_]+")


def _tokenize(text: str) -> list[str]:
    """Tokenize text into normalized lowercase terms."""
    return TOKEN_RE.findall((text or "").lower())


def load_knowledge_corpus(scheme_name: str | None = None) -> list[dict]:
    """Load static JSON rules plus live admin-configured DocumentRequirement records."""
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

    # Include live admin-configured DB rules so edits reflect immediately in RAG
    try:
        req_query = DocumentRequirement.query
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
        # Allows unit testing corpus loading even outside Flask app context
        pass

    return corpus


def retrieve_relevant_passages(query: str, scheme_name: str | None = None, top_k: int = 3) -> list[dict]:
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
        if sim > 0:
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
                                "You are FormGuard AI's checklist assistant. Explain deterministic validation "
                                "results using ONLY the provided facts and cited rule passages. Never invent "
                                "missing values and never claim to verify document authenticity."
                            ),
                        },
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.1,
                    "max_tokens": 250,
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
    passages = retrieve_relevant_passages(query, scheme_name=scheme_name, top_k=2)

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
    """Answer an applicant or admin question using grounded RAG retrieval."""
    passages = retrieve_relevant_passages(question, scheme_name=scheme_name, top_k=3)
    if not passages:
        return {
            "mode": "deterministic_rag_fallback",
            "answer": (
                "No specific rule passage matched your question in the knowledge base. "
                "Please check your scheme's configured checklist requirements or ask about "
                "missing documents, file formats, name/date mismatches, or OCR review."
            ),
            "citations": [],
        }

    prompt = (
        f"Question: {question}\nScheme: {scheme_name}\nRetrieved Passages:\n"
        + "\n".join(f"- [{p['source_id']}] {p['title']}: {p['content']}" for p in passages)
    )
    llm_text = _call_external_llm(prompt, ai_provider, ai_api_key, ai_model)

    if llm_text:
        return {"mode": f"llm_{ai_provider}", "answer": llm_text, "citations": passages}

    summary_lines = [f"[{p['source_id']}] {p['title']}: {p['content']}" for p in passages]
    return {
        "mode": "deterministic_rag_fallback",
        "answer": "Based on the configured FormGuard AI rules:\n" + "\n".join(summary_lines),
        "citations": passages,
    }
