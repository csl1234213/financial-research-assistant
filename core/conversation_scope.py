"""Resolve only short annual-fact references, never facts from past answers."""

import re

from agent.planning.entity_extractor import extract_companies
from core.financial_metric_registry import FINANCIAL_METRIC_REGISTRY

PREVIOUS = re.compile(r"(?:那)?(?:上(?:一)?年|前一年)(?:呢)?|(?:what about )?(?:the )?previous (?:fiscal )?year", re.I)


def _slots(text):
    if len(text) > 512:
        return None
    companies = extract_companies(text)
    years = set(re.findall(r"(?<!\d)((?:19|20)\d{2})(?!\d)", text))
    metric = FINANCIAL_METRIC_REGISTRY.resolve_query_metric(text)
    scopes = set(re.findall(r"母公司|合并|parent company|consolidated", text, re.I))
    # No implicit conversion of quarters, segments, dates, or comparative queries into annual queries.
    remaining = text
    for term in [metric.matched_alias or "", *companies, *years, *scopes]:
        if term:
            remaining = re.sub(re.escape(term), "", remaining, flags=re.I)
    remaining = re.sub(
        r"what (?:is|was)|what about|how much|FY|年|的|是多少|多少|那|呢|[？?，,。\s]", "", remaining, flags=re.I
    )
    if remaining or len(companies) > 1 or len(years) > 1 or len(scopes) > 1:
        return None
    return (next(iter(companies), ""), next(iter(years), ""), metric.matched_alias or "", next(iter(scopes), ""))


def resolve_reference(question, history):
    """Return (effective question, needs clarification). Standalone turns are unchanged."""

    def step(text, prior):
        text = text.strip().rstrip("？?。").strip()
        if PREVIOUS.fullmatch(text):
            if not prior or int(prior[1]) <= 1900:
                return None, True
            return (prior[0], str(int(prior[1]) - 1), *prior[2:]), True
        fields = _slots(text)
        if fields is None:
            return None, False
        company, year, metric, scope = fields
        if company and year and metric:
            return fields, False
        if not any(fields):
            return None, False
        if not prior:
            return None, True
        return (company or prior[0], year or prior[1], metric or prior[2], scope or prior[3]), True

    current, short = step(question, None)
    if not short:
        return question, False
    prior = None
    for msg in history or ():
        if msg.get("role") == "user":
            prior, _ = step(str(msg.get("content", "")), prior)
    current, _ = step(question, prior)
    if not current:
        return question, True
    company, year, metric, scope = current
    return " ".join(filter(None, (company, f"FY{year}", scope, metric))), False


def scope_anchor(messages):
    """A bounded, derived user-only scope, not a persisted memory or a fact."""
    users = [m for m in messages if m.get("role") == "user"]
    if not users:
        return None
    last = users[-1]
    text, unclear = resolve_reference(last["content"], users[:-1])
    slots = None if unclear else _slots(text)
    if not slots or not all(slots[:3]) or not last.get("message_id"):
        return None
    company, year, metric, scope = slots
    return {
        "role": "user",
        "content": " ".join(filter(None, (company, f"FY{year}", scope, metric))),
        "scope_summary": {"version": 1, "through_message_id": last["message_id"]},
    }
