"""Owner-scoped wrapper over the existing source-validated financial lookup."""

from agent.tools.base_tool import BaseTool
from agent.tools.tool_enums import ToolStatus, ToolType
from agent.tools.tool_models import ToolCapability, ToolMetadata
from agent.tools.tool_result import ToolResult


class VerifiedFactTool(BaseTool):
    @property
    def metadata(self):
        return ToolMetadata(
            "verified_fact", ToolType.CUSTOM, "Read one verified owned financial fact", "1", ToolCapability()
        )

    def supports(self, context):
        return bool(context.tenant_id and context.user_id) and set(context.parameters) == {
            "query",
            "company",
            "canonical_metric",
            "fiscal_year",
            "period_semantics",
            "response_language",
        }

    def execute(self, context):
        from core.structured_financial_query import StructuredLookupStatus, lookup_persisted_financial_fact

        if not self.supports(context):
            raise PermissionError("OWNER_REQUIRED")
        result = lookup_persisted_financial_fact(
            **context.parameters, tenant_id=context.tenant_id, owner_user_id=context.user_id
        )
        if result.status != StructuredLookupStatus.FOUND or not result.evidence:
            return ToolResult(ToolStatus.FAILED, error="NO_VERIFIED_OWNED_FACT")
        return ToolResult(
            ToolStatus.SUCCESS,
            output={
                "answer": result.answer,
                "citations": [{"source": e.source, **e.metadata} for e in result.evidence],
            },
        )
