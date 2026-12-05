"""Compare registered API bindings and identity checks with the documented inventory."""

import csv
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from fastapi.routing import APIRoute, iter_route_contexts

from agentic_rag.agent.service import AgentService
from agentic_rag.api.app import _evaluation_principal, _principal, create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.integrations.data_juicer_service import create_juicer_app
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings

_CSV = Path(__file__).resolve().parents[1] / "docs/api-endpoints.csv"
_OPTIONAL_MODULES = {
    "database_connections",
    "long_horizon",
    "mcp_services",
    "models",
    "organization_accounts",
    "semantic_models",
    "source_sync",
    "subagents",
    "web_search",
}
_DOCUMENTATION = {
    (method, path)
    for method in ("GET", "HEAD")
    for path in ("/docs", "/docs/oauth2-redirect", "/openapi.json", "/redoc")
}
_ANONYMOUS_MAIN = {
    ("GET", "/health/live"),
    ("GET", "/health/ready"),
    ("POST", "/v1/auth/login"),
    ("POST", "/v1/auth/organizations"),
}
_EXPLICIT_SESSION_CHECK = ("DELETE", "/v1/auth/session")


def _has_principal(dependant):
    """Follow FastAPI's transitive dependencies, including administrator wrappers."""
    return dependant.call in (_principal, _evaluation_principal) or any(
        _has_principal(dependency) for dependency in dependant.dependencies
    )


class RuntimeApiInventoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with _CSV.open(encoding="utf-8", newline="") as stream:
            cls.inventory = list(csv.DictReader(stream))

    def _expected(self, service, *, optional=True):
        return [
            (row["method"], row["path"])
            for row in self.inventory
            if row["service"] == service
            and (
                optional
                or Path(row["source"].rsplit(":", 1)[0]).stem not in _OPTIONAL_MODULES
            )
        ]

    def _assert_main(self, settings, *, optional):
        agent = AsyncMock(spec=AgentService) if optional else None
        # Route composition does not run the lifespan, workers or model transport.
        app = create_app(
            settings, business_runtime=BusinessRuntime(CapabilityExecutor([]), agent)
        )
        self.addCleanup(app.state.platform.database.close)
        api, framework, without_principal = [], [], []
        for route in iter_route_contexts(app.routes):
            bindings = [(method, route.path) for method in (route.methods or ())]
            if isinstance(route.original_route, APIRoute):
                self.assertTrue(bindings, route.path)
                api.extend(bindings)
                if not _has_principal(route.dependant):
                    without_principal.extend(bindings)
            else:
                self.assertTrue(bindings, route)
                framework.extend(bindings)
        self.assertCountEqual(api, self._expected("nex-api", optional=optional))
        self.assertCountEqual(
            framework, _DOCUMENTATION if settings.docs_enabled else []
        )
        exceptions = _ANONYMOUS_MAIN | {_EXPLICIT_SESSION_CHECK}
        self.assertCountEqual(without_principal, exceptions.intersection(api))

    def test_main_bearer_configuration_matches_inventory_without_framework_docs(self):
        with TemporaryDirectory() as directory:
            self._assert_main(
                AppSettings(
                    database_path=":memory:",
                    auth_mode="bearer",
                    auth_secret="route-inventory-fixture-only",
                    docs_enabled=False,
                    long_horizon_db_path=str(Path(directory) / "tasks.db"),
                ),
                optional=True,
            )

    def test_minimal_configuration_only_omits_documented_optional_modules(self):
        self._assert_main(AppSettings(database_path=":memory:"), optional=False)

    def test_cleaning_service_registers_only_its_documented_bindings(self):
        with (
            patch.dict(
                "os.environ",
                {
                    "AGENTIC_RAG_DJ_SERVICE_TOKEN": "route-inventory-cleaner-fixture-only",
                    "AGENTIC_RAG_DJ_SOURCE_ROOT": "synthetic-source",
                },
            ),
            patch("agentic_rag.integrations.data_juicer_service.DataJuicerEngine"),
        ):
            app = create_juicer_app()
        actual = []
        for route in iter_route_contexts(app.routes):
            self.assertIsInstance(route.original_route, APIRoute)
            self.assertTrue(route.methods, route.path)
            actual.extend((method, route.path) for method in route.methods)
        self.assertCountEqual(actual, self._expected("data-juicer"))
