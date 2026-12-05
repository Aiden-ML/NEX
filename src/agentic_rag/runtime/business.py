"""Composition root for API models, upstream adapters and business capabilities."""

import json
import os
from dataclasses import dataclass

from agentic_rag.agent.service import AgentService
from agentic_rag.capabilities.china_finance import ChinaFinancialService
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.finance import register_financial_capabilities
from agentic_rag.capabilities.finrobot import FinRobotCapabilityService
from agentic_rag.capabilities.research import register_research_capabilities
from agentic_rag.capabilities.search import register_rag_search
from agentic_rag.providers.china_finance import AktoolsFinancialClient
from agentic_rag.providers.finrobot import FinRobotDataSettings, FinRobotRuntime
from agentic_rag.providers.model import ModelConnection
from agentic_rag.providers.pipeshub_gateway import (
    PipesHubGateway,
    load_pipeshub_bindings,
)
from agentic_rag.retrieval.protocol import Retriever
from agentic_rag.runtime.business_limits import BusinessLimits


@dataclass(slots=True)
class BusinessRuntime:
    """Configured capability and Agent services plus owned upstream resources."""

    executor: CapabilityExecutor
    agent: AgentService | None = None
    pipeshub: PipesHubGateway | None = None
    china_finance: ChinaFinancialService | None = None

    async def close(self) -> None:
        """Release clients owned by this runtime at application shutdown."""

        try:
            if self.pipeshub is not None:
                await self.pipeshub.close()
        finally:
            if self.china_finance is not None:
                await self.china_finance.close()


def build_business_runtime(
    *, rag_retriever: Retriever | None = None
) -> BusinessRuntime:
    """Build only configured capabilities; reject incomplete credential settings.

    Model, PipesHub and data storage are independently configurable. No local
    embedding or language model is loaded. Credentials come from deployment env
    or a trusted account-binding file and never from model-generated arguments.
    """

    limits = BusinessLimits.from_env()
    model_values = tuple(
        os.getenv(f"AGENTIC_RAG_LLM_{key}", "")
        for key in ("BASE_URL", "MODEL", "API_KEY")
    )
    if any(model_values) and not all(model_values):
        raise ValueError("LLM base URL, model and API key must be configured together")
    try:
        extra_body = json.loads(os.getenv("AGENTIC_RAG_LLM_EXTRA_BODY", "{}"))
    except ValueError as exc:
        raise ValueError("LLM extra body must be a valid JSON object") from exc
    connection = (
        ModelConnection(*model_values, extra_body=extra_body)
        if all(model_values)
        else None
    )
    pipeshub_url = os.getenv("AGENTIC_RAG_PIPESHUB_URL")
    bindings_file = os.getenv("AGENTIC_RAG_PIPESHUB_BINDINGS_FILE")
    if bool(pipeshub_url) != bool(bindings_file):
        raise ValueError(
            "PipesHub URL and account binding file must be configured together"
        )
    registrations = (
        [register_rag_search(rag_retriever)] if rag_retriever is not None else []
    )
    gateway = None
    if pipeshub_url:
        gateway = PipesHubGateway(
            pipeshub_url,
            load_pipeshub_bindings(bindings_file),
            timeout_seconds=limits.pipeshub_timeout_seconds,
        )
        if rag_retriever is None:
            registrations.append(register_rag_search(gateway))
        registrations.extend(register_research_capabilities(gateway))
    china_url = os.getenv("AGENTIC_RAG_CHINA_FINANCE_URL")
    china_token = os.getenv("AGENTIC_RAG_CHINA_FINANCE_TOKEN")
    if china_token and not china_url:
        raise ValueError("Chinese financial data token requires a service URL")
    china = (
        ChinaFinancialService(AktoolsFinancialClient(china_url, token=china_token))
        if china_url
        else None
    )
    finance = None
    if (
        connection is not None
        and os.getenv("AGENTIC_RAG_FINROBOT_ENABLED", "true").lower() == "true"
    ):
        finance = FinRobotRuntime(
            connection,
            os.getenv("AGENTIC_RAG_FINROBOT_CACHE_ROOT", "data/finance"),
            data_settings=FinRobotDataSettings(
                **{
                    name: os.getenv(f"AGENTIC_RAG_FINROBOT_{name.upper()}", "")
                    for name in FinRobotDataSettings.__dataclass_fields__
                }
            ),
        )
    if finance is not None or china is not None:
        registrations.extend(
            register_financial_capabilities(
                FinRobotCapabilityService() if finance is not None else None,
                finance.resources if finance is not None else None,
                china=china,
            )
        )
    executor = CapabilityExecutor(
        registrations, timeout_seconds=limits.capability_timeout_seconds
    )
    return BusinessRuntime(
        executor,
        AgentService(executor, connection, timeout_seconds=limits.agent_timeout_seconds)
        if connection
        else None,
        gateway,
        china,
    )
