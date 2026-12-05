"""Fast Agent integration kept behind a small platform-owned adapter."""

from collections.abc import Callable, Sequence
from typing import Any

from fast_agent import FastAgent

from agentic_rag import PROJECT_NAME
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal, ToolTrace
from agentic_rag.retrieval.protocol import Retriever
from agentic_rag.tools.business import build_business_tools
from agentic_rag.tools.rag_search import build_rag_search_tool

AGENT_INSTRUCTION = f"""你是 {PROJECT_NAME} 企业知识助手。

先判断问题是否需要企业资料。需要时必须调用 rag_search，依据检索到的证据回答，
并用 [来源标题](来源链接) 或 [来源标题] 标记引用。证据不足时明确说明，不得编造来源。
只有在证据已经足够、工具返回错误且不可恢复，或达到运行时限制时才停止。
"""


def build_fast_agent(
    retriever: Retriever,
    principal: Principal,
    *,
    model: str | None = None,
    trace_sink: Callable[[ToolTrace], None] | None = None,
    business_tools: Sequence[Callable[..., Any]] = (),
    capability_executor: CapabilityExecutor | None = None,
) -> FastAgent:
    """Create a FastAgent with RAG and optional business capability tools."""

    tools = (
        build_business_tools(capability_executor, principal, trace_sink=trace_sink)
        if capability_executor is not None
        else [build_rag_search_tool(retriever, principal, trace_sink=trace_sink)]
    )
    fast = FastAgent(PROJECT_NAME, parse_cli_args=False, quiet=True)
    fast.agent(
        name="rag_agent",
        instruction=AGENT_INSTRUCTION,
        function_tools=[*tools, *business_tools],
        model=model,
        default=True,
    )(_agent_definition)
    return fast


def build_platform_agent(
    retriever: Retriever,
    principal: Principal,
    *,
    finrobot_service: Any | None = None,
    finrobot_deps: Any | None = None,
    finrobot_agents: dict[str, Any] | None = None,
    model: str | None = None,
    trace_sink: Callable[[ToolTrace], None] | None = None,
    capability_executor: CapabilityExecutor | None = None,
) -> FastAgent:
    """Build the platform Agent with RAG and configured business tools.

    FinRobot dependencies are injected by the application composition root.
    This keeps credential, provider and artifact-store construction outside the
    Agent adapter while still registering business capabilities in one place.
    """

    business_tools: list[Callable[..., Any]] = []
    if capability_executor is not None and finrobot_service is not None:
        raise ValueError("use capability_executor or legacy finrobot_service, not both")
    if finrobot_service is not None:
        if finrobot_deps is None or finrobot_agents is None:
            raise ValueError(
                "finrobot_deps and finrobot_agents are required with finrobot_service"
            )
        from agentic_rag.capabilities.finrobot import build_finrobot_tools

        business_tools = build_finrobot_tools(
            finrobot_service,
            deps=finrobot_deps,
            agents=finrobot_agents,
            trace_sink=trace_sink,
        )
    return build_fast_agent(
        retriever,
        principal,
        model=model,
        trace_sink=trace_sink,
        business_tools=business_tools,
        capability_executor=capability_executor,
    )


async def _agent_definition() -> None:
    """Declaration hook consumed by FastAgent's decorator API."""


class FastAgentSession:
    """Own the FastAgent lifecycle for one configured platform process."""

    def __init__(self, fast: FastAgent) -> None:
        self._fast = fast
        self._context: Any | None = None
        self._agents: Any | None = None

    async def start(self) -> None:
        """Start FastAgent resources before serving requests."""

        self._context = self._fast.run()
        self._agents = await self._context.__aenter__()

    async def close(self) -> None:
        """Release FastAgent resources."""

        if self._context is not None:
            await self._context.__aexit__(None, None, None)
            self._context = None
            self._agents = None

    async def ask(self, message: str) -> str:
        """Send one user request through the configured Agent."""

        if self._agents is None:
            raise RuntimeError("FastAgentSession is not started")
        result = await self._agents.send(message)
        return str(result)
