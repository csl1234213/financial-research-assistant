"""Conservative byte-based estimate, not provider token telemetry."""

import json


def estimate(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def guard(request, window, output, *, tools=None, schema=None):
    required = estimate([request.system_prompt, request.messages, tools, schema])
    if required + output + max(128, window // 10) > window:
        raise ValueError("MODEL_CONTEXT_BUDGET_EXCEEDED")


def recent_turns(messages, budget=4096):
    """Keep a contiguous suffix of complete turns; never splice tool exchanges."""
    groups = []
    for msg in messages:
        if msg.get("role") == "user":
            groups.append([])
        if groups:
            groups[-1].append(msg)
    kept = []
    for group in reversed(groups):
        if group[-1].get("role") != "assistant" or len(group) < 2:
            break
        pending = set()
        for msg in group[1:]:
            if msg.get("role") == "assistant" and not pending:
                ids = [c.get("id") or c.get("function", {}).get("name") for c in msg.get("tool_calls", [])]
                if None in ids or len(ids) != len(set(ids)):
                    break
                pending = set(ids)
            elif msg.get("role") == "tool" and (key := msg.get("tool_call_id") or msg.get("tool_name")) in pending:
                pending.remove(key)
            else:
                break
        else:
            cost = estimate(group)
            if not pending and cost <= budget:
                kept.append(group)
                budget -= cost
                continue
        break
    return [msg for group in reversed(kept) for msg in group]
