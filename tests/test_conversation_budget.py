import pytest

from core.conversation_scope import resolve_reference, scope_anchor
from llm.context_budget import estimate, guard, recent_turns
from llm.providers.provider_models import ChatRequest


def test_fixed_reference_sequence_and_topic_boundaries():
    history = []
    for q, expected in [
        ("贵州茅台2025年总资产是多少？", "贵州茅台2025年总资产是多少？"),
        ("那上一年呢？", "贵州茅台 FY2024 总资产"),
        ("净利润呢？", "贵州茅台 FY2024 净利润"),
        ("Apple FY2023 total assets", "Apple FY2023 total assets"),
        ("the previous fiscal year?", "Apple FY2022 total assets"),
    ]:
        assert resolve_reference(q, history) == (expected, False)
        history += [{"role": "user", "content": q}, {"role": "assistant", "content": "Tesla FY2000 USD 123456"}]
    history += [{"role": "user", "content": "compare Apple and Tesla FY2024"}]
    assert resolve_reference("那上一年呢？", history)[1]
    assert scope_anchor(history) is None


def test_atomic_window_and_versioned_summary():
    first = [
        {"role": "user", "content": "Apple FY2025 total assets", "message_id": 7},
        {"role": "assistant", "content": "误导 USD 12345" * 500},
    ]
    last = [{"role": "user", "content": "thanks"}, {"role": "assistant", "content": "hi"}]
    assert recent_turns(first + last, estimate(last)) == last
    anchor = scope_anchor(first)
    assert anchor["scope_summary"] == {"version": 1, "through_message_id": 7}
    assert "12345" not in str(anchor)
    assert resolve_reference("previous year", [anchor]) == ("Apple FY2024 total assets", False)
    group = [
        last[0],
        {"role": "assistant", "tool_calls": [{"id": "a"}]},
        {"role": "tool", "tool_call_id": "a", "content": "42"},
        last[1],
    ]
    assert recent_turns(group, estimate(group)) == group
    assert recent_turns(group, estimate(group) - 1) == []
    assert recent_turns([group[0], group[2], group[3]]) == []


def test_budget_keeps_required_evidence_whole_or_refuses():
    request = ChatRequest([{"role": "user", "content": "FY2025 USD 123.45 [1]"}], system_prompt="system")
    guard(request, 1024, 128)
    for kwargs in ({"tools": ["工具" * 200]}, {"schema": {"description": "年度" * 200}}):
        with pytest.raises(ValueError, match="BUDGET_EXCEEDED"):
            guard(request, 1024, 128, **kwargs)
    assert request.messages[0]["content"] == "FY2025 USD 123.45 [1]"


def test_parent_scope_switch_and_long_chinese_input():
    history = [{"role": "user", "content": "贵州茅台 FY2025 合并 总资产"}]
    assert resolve_reference("母公司总资产呢？", history) == ("贵州茅台 FY2025 母公司 总资产", False)
    question = "贵州茅台年度财务报告" * 3000
    req = ChatRequest([{"role": "user", "content": question}])
    with pytest.raises(ValueError, match="MODEL_CONTEXT_BUDGET_EXCEEDED"):
        guard(req, 8192, 512)
    assert req.messages[0]["content"] == question
