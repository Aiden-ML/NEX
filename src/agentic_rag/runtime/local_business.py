"""Compose local business wrappers over existing source ACLs, operators and model lifecycles."""

import re
from dataclasses import replace
from typing import Annotated, Literal

from pydantic import Field

from agentic_rag.capabilities.contracts import (
    CapabilityError,
    CapabilityInput,
    CapabilityOutput,
    CapabilityRegistration,
)
from agentic_rag.capabilities.local_finance import register_local_financial_analysis
from agentic_rag.capabilities.research import (
    AnnualReportInput,
    register_research_capabilities,
)
from agentic_rag.providers.local_research import LocalResearchBackend


class LocalAnnualReportInput(AnnualReportInput):
    """Optionally select an actual local published version, independent of PipesHub IDs."""

    document_version_id: str | None = Field(
        default=None, pattern=r"^docver_[a-f0-9]{32}$"
    )


class DecisionSupportInput(CapabilityInput):
    """Evidence-based operational options; this is not a market valuation or IC memo."""

    topic: str = Field(min_length=1, max_length=4000)
    document_version_ids: tuple[
        Annotated[str, Field(pattern=r"^docver_[a-f0-9]{32}$")], ...
    ] = Field(default=(), max_length=5)
    options: tuple[Annotated[str, Field(min_length=1, max_length=1000)], ...] = Field(
        default=(), max_length=6
    )
    constraints: tuple[Annotated[str, Field(min_length=1, max_length=1000)], ...] = (
        Field(default=(), max_length=8)
    )
    scope: Literal["internal", "web", "all"] = "internal"


def register_local_business(executor, data, *, retriever=None):
    """Install real local routes after data/model services exist, preserving native routes.

    Model identity is provided by a trusted task-local execution scope; no
    model key, endpoint, caller identity or permission can be supplied as input.
    Configured PipesHub research remains the default unless a local annual
    report is explicitly selected. Securities analysis retains its original route.
    retriever is the host-selected ACL-bound route used for implicit local search.
    """
    existing = {item.name: item for item in executor.registrations()}
    local = LocalResearchBackend(data, executor, retriever=retriever)
    registrations = {item.name: item for item in register_research_capabilities(local)}
    for name, registration in registrations.items():
        if name != "annual_report_analysis" and name not in existing:
            executor.configure(name, registration)
    native_annual = existing.get("annual_report_analysis")

    async def annual(request, context):
        if request.document_version_id:
            if request.record_ids:
                raise CapabilityError(
                    "invalid_input",
                    "Choose local document ID or upstream record IDs, not both",
                )
            try:
                version = data.get_chat_reference(
                    context.principal, request.document_version_id
                )
            except (KeyError, PermissionError) as error:
                raise CapabilityError(
                    "access_denied", "Selected annual report is unavailable"
                ) from error
            if (
                request.company.casefold() not in version.name.casefold()
                or not re.search(rf"(?<!\d){request.year}(?!\d)", version.name)
            ):
                return CapabilityOutput(
                    summary="The selected document does not identify the requested company and annual-report year; no analysis was generated.",
                    status="partial",
                    warnings=(
                        "Source title does not verify the requested annual-report year and company.",
                    ),
                )

            # Reuse the existing task wrapper, title/year check and page check.
            class SelectedReport:
                async def research(self, query, principal, **kwargs):
                    kwargs["record_ids"] = (request.document_version_id,)
                    return await local.research(query, principal, **kwargs)

            selected = next(
                item
                for item in register_research_capabilities(SelectedReport())
                if item.name == "annual_report_analysis"
            )
            original = AnnualReportInput.model_validate(
                request.model_dump(exclude={"document_version_id"})
            )
            return await selected.handler(original, context)
        if native_annual:
            original = native_annual.input_model.model_validate(
                request.model_dump(exclude={"document_version_id"})
            )
            return await native_annual.handler(original, context)
        if request.record_ids:
            raise CapabilityError(
                "not_configured",
                "Upstream record IDs require configured PipesHub; select a local document version",
            )
        original = AnnualReportInput.model_validate(
            request.model_dump(exclude={"document_version_id"})
        )
        return await registrations["annual_report_analysis"].handler(original, context)

    executor.configure(
        "annual_report_analysis",
        CapabilityRegistration(
            "annual_report_analysis",
            "分析指定公司及年度的已发布本地年报（可选document_version_id），返回真实版本/页码和证据缺口；已配置PipesHub时保留其原有来源路由。",
            LocalAnnualReportInput,
            annual,
        ),
    )
    executor.configure(
        "financial_analysis",
        register_local_financial_analysis(local, existing.get("financial_analysis")),
    )

    async def decision(request, context):
        query = (
            f"Decision topic: {request.topic}\nOptions: {list(request.options)}\nConstraints: {list(request.constraints)}\n"
            "Compare feasible options against the stated constraints using only source evidence. Separate verified facts, calculations, assumptions and judgment. "
            "Give a conditional recommendation and what evidence could change it. If inputs are insufficient, withhold the decision. Do not produce DCF, LBO, market prices or investment recommendations."
        )
        result = await local.research(
            query,
            context.principal,
            scope=request.scope,
            run_id=context.run_id,
            record_ids=request.document_version_ids,
        )
        return replace(
            result,
            structured_data={
                **result.structured_data,
                "analysis": "decision_support",
                "options": list(request.options),
                "constraints": list(request.constraints),
                "valuation_performed": False,
            },
        )

    executor.configure(
        "decision_support",
        CapabilityRegistration(
            "decision_support",
            "基于当前授权资料对比业务方案与约束，给出有证据的条件性决策建议和缺口；不冒充证券估值或投资委员会分析。",
            DecisionSupportInput,
            decision,
        ),
    )
