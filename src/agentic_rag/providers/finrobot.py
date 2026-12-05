"""Request-owned FinRobot resources, configured with a replaceable API model."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Any

from agentic_rag.capabilities.contracts import ExecutionContext
from agentic_rag.providers.model import ModelConnection


@dataclass(frozen=True, slots=True)
class FinRobotResources:
    """Canonical dependencies and sub-agents consumed by existing pipelines."""

    deps: Any
    agents: dict[str, Any]


@dataclass(frozen=True, slots=True)
class FinRobotDataSettings:
    """Optional market-data credentials; SEC requires the operator's real contact."""

    fmp_api_key: str = field(default="", repr=False)
    finnhub_api_key: str = field(default="", repr=False)
    alpha_vantage_api_key: str = field(default="", repr=False)
    adanos_api_key: str = field(default="", repr=False)
    sec_user_agent: str = field(default="", repr=False)


class FinRobotRuntime:
    """Build native dependencies lazily and release them after each execution.

    Cache files are partitioned by a hash of the authenticated tenant. The
    native teardown also closes process-level provider singletons, so runs are
    serialized inside this runtime. No FinRobot desktop server is required.
    """

    def __init__(
        self,
        connection: ModelConnection,
        cache_root: str | Path,
        *,
        data_settings: FinRobotDataSettings | None = None,
    ) -> None:
        self._connection = connection
        self._cache_root = Path(cache_root)
        self._data_settings = data_settings or FinRobotDataSettings()
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def resources(
        self, context: ExecutionContext
    ) -> AsyncIterator[FinRobotResources]:
        """Yield per-call native dependencies; API keys never enter saved settings."""

        from finrobot.config import FinRobotSettings, ProviderConfig
        from finrobot.engine.agents.factory import create_sub_agents
        from finrobot.engine.data.factory import build_data_layer, shutdown_data_layer
        from finrobot.engine.deps import FinRobotDeps
        from pydantic_ai.models.openai import OpenAIChatModel

        from agentic_rag.providers.earnings import YahooEarningsProvider

        extra_body = deepcopy(self._connection.extra_body)

        class ConfiguredFinRobotSettings(FinRobotSettings):
            """Apply API options to every native factory call, including helper agents."""

            def create_model(self, model_name: str | None = None) -> Any:
                native_model = super().create_model(model_name)
                if not extra_body:
                    return native_model
                if not isinstance(native_model, OpenAIChatModel):
                    raise TypeError("extra body requires an OpenAI-compatible model")
                native_settings = native_model.settings or {}
                return OpenAIChatModel(
                    native_model.model_name,
                    provider=native_model.provider,
                    profile=native_model.profile,
                    settings={
                        **native_settings,
                        "extra_body": {
                            **native_settings.get("extra_body", {}),
                            **deepcopy(extra_body),
                        },
                    },
                )

        async with self._lock:
            tenant_key = sha256(context.principal.tenant_id.encode()).hexdigest()
            cache_directory = self._cache_root / tenant_key
            cache_directory.mkdir(parents=True, exist_ok=True)
            settings = ConfiguredFinRobotSettings(
                model_name=f"platform:{self._connection.model}",
                custom_providers=[
                    ProviderConfig(
                        id="platform",
                        label="Platform API",
                        kind="openai-compatible",
                        base_url=self._connection.base_url,
                    )
                ],
                cache_db_path=str(cache_directory / "financial_data.db"),
                **asdict(self._data_settings),
            ).with_provider_keys({"platform": self._connection.api_key})
            settings.validate_runtime_config()
            data_layer = build_data_layer(settings)
            data_layer.add_providers([YahooEarningsProvider()])
            try:
                yield FinRobotResources(
                    FinRobotDeps(data_layer=data_layer, settings=settings),
                    create_sub_agents(settings),
                )
            finally:
                await shutdown_data_layer(data_layer)
