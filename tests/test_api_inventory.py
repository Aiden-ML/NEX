"""Keep static route accounting honest without importing the application."""

import csv
import importlib.util
import io
import re
import textwrap
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts/export_api_inventory.py"
_SPEC = importlib.util.spec_from_file_location("api_inventory", _SCRIPT)
_INVENTORY = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_INVENTORY)


class ApiInventoryTests(unittest.TestCase):
    """Exercise declarations which a decorator-only route search can miss."""

    def extract(self, source):
        return _INVENTORY.extract_routes(
            textwrap.dedent(source), "api/example.py", "test"
        )

    def test_authorization_guide_covers_every_registered_binding_once(self):
        prefixes = {
            "企业权限接口": "/v1/workspace/access",
            "数据源与文档的直接授权": "/v1/data",
            "资料入库与处理": "/v1/data",
            "数据库连接与语义模型": "/v1/data",
            "对话、个人空间和写入审批": "/v1/workspace",
            "频道与私聊": "/v1/workspace/collaboration",
            "工作空间模型和工具服务": "/v1/workspace",
            "任务面板": "/v1/workspace/taskboard",
            "评测中台和数据治理": "/v1/evaluations",
        }
        route_pattern = re.compile(r"`(GET|HEAD|POST|PUT|PATCH|DELETE) (/[^`\s]+)`")
        guide = (_ROOT / "docs/api.md").read_text(encoding="utf-8")
        documented = []
        prefix = ""
        for line in guide.splitlines():
            if heading := re.fullmatch(r"#{2,3} (.+)", line):
                prefix = prefixes.get(heading[1], "")
            if line.startswith("|"):
                service = (
                    "data-juicer" if line.startswith("| Data-Juicer |") else "nex-api"
                )
                for method, path in route_pattern.findall(line):
                    if not path.startswith("/v1/"):
                        path = prefix + path
                    documented.append((service, method, path))

        inventory = csv.DictReader(io.StringIO(_INVENTORY.inventory(_ROOT)))
        self.assertCountEqual(
            documented,
            [(row["service"], row["method"], row["path"]) for row in inventory],
        )

    def test_prefix_and_dependency_alias_survive_nested_factories(self):
        rows = self.extract("""
            def factory(service, principal_dependency):
                router = APIRouter(prefix="/v1/items")
                Caller = Annotated[Principal, Depends(principal_dependency)]
                @router.get("/{item_id}")
                def read(item_id: str, principal: Caller):
                    return service.get(principal, item_id)
                return router
        """)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["path"], "/v1/items/{item_id}")
        self.assertEqual(rows[0]["declared_dependencies"], "principal_dependency")
        self.assertEqual(rows[0]["direct_calls"], "service.get")

    def test_method_loops_keep_the_enclosing_handler_scope(self):
        rows = self.extract("""
            def first():
                router = APIRouter(prefix="/first")
                def bridge(principal = Depends(first_identity)):
                    return first_service.bridge(principal)
                for method in ("GET", "HEAD"):
                    router.add_api_route("/bridge", bridge, methods=[method])
            def second():
                router = APIRouter(prefix="/second")
                def bridge(principal = Depends(second_identity)):
                    return second_service.bridge(principal)
                for method in ("POST", "DELETE"):
                    router.add_api_route("/bridge", bridge, methods=[method])
        """)
        self.assertEqual(len(rows), 4)
        for row in rows:
            if row["path"].startswith("/first"):
                self.assertEqual(row["declared_dependencies"], "first_identity")
                self.assertEqual(row["direct_calls"], "first_service.bridge")
            else:
                self.assertEqual(row["declared_dependencies"], "second_identity")
                self.assertEqual(row["direct_calls"], "second_service.bridge")

    def test_unknown_router_is_not_silently_omitted(self):
        with self.assertRaisesRegex(ValueError, "Unknown route owner"):
            self.extract("""
                router = custom_router()
                @router.get("/unresolved")
                def read(): pass
            """)

    def test_literal_path_loops_and_router_guards_are_retained(self):
        rows = self.extract("""
            router = APIRouter(prefix="/v1", dependencies=[Depends(router_guard)])
            for path in ("/one", "/two"):
                @router.get(path, dependencies=[Depends(route_guard)])
                def read(): pass
        """)
        self.assertEqual({row["path"] for row in rows}, {"/v1/one", "/v1/two"})
        self.assertTrue(
            all(
                row["declared_dependencies"] == "route_guard; router_guard"
                for row in rows
            )
        )

    def test_dynamic_paths_and_method_sources_fail_explicitly(self):
        for declaration in (
            "router = APIRouter(prefix=read_prefix())",
            'router = APIRouter(prefix="/v1")\n@router.get(read_path())\ndef read(): pass',
            'router = APIRouter()\ndef bridge(): pass\nfor method in read_methods():\n    router.add_api_route("/bridge", bridge, methods=[method])',
        ):
            with (
                self.subTest(declaration=declaration),
                self.assertRaisesRegex(ValueError, "Unresolved route expression"),
            ):
                self.extract(declaration)

    def test_multi_method_decorators_are_counted_separately(self):
        rows = self.extract("""
            app = FastAPI()
            @app.api_route("/probe", methods=["GET", "HEAD"])
            def probe(): pass
        """)
        self.assertEqual({row["method"] for row in rows}, {"GET", "HEAD"})
        self.assertTrue(all(row["declared_dependencies"] == "" for row in rows))

    def test_configuration_reassignments_do_not_become_dependency_aliases(self):
        rows = self.extract("""
            settings = settings or AppSettings.from_env()
            app = FastAPI(docs_url="/docs" if settings.docs_enabled else None)
            @app.get("/health/live")
            def live(): return {"status": "ok"}
        """)
        self.assertEqual(rows[0]["declared_dependencies"], "")
        with self.assertRaisesRegex(ValueError, "Cyclic dependency alias"):
            self.extract("""
                Caller = Caller
                app = FastAPI()
                @app.get("/items")
                def read(principal: Caller): pass
            """)

    def test_csv_preserves_calls_and_marks_only_direct_literal_hints(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            api = root / "src/agentic_rag/api"
            integrations = root / "src/agentic_rag/integrations"
            frontend = root / "frontend/components"
            for folder in (api, integrations, frontend):
                folder.mkdir(parents=True)
            (api / "app.py").write_text(
                """app = FastAPI()
@app.get("/v1/items/{item_id}")
def read(): return service.get("label, with comma")
@app.get("/v1/other")
def other(): pass
""",
                encoding="utf-8",
            )
            (integrations / "data_juicer_service.py").write_text("", encoding="utf-8")
            (frontend / "Items.tsx").write_text(
                'const path = `/v1/items/${encodeURIComponent(id)}?limit=5`; const other = base + "/other";',
                encoding="utf-8",
            )
            rows = list(csv.DictReader(io.StringIO(_INVENTORY.inventory(root))))
            self.assertEqual(len(rows), 2)
            self.assertEqual(
                rows[0]["frontend_literal_hints"], "frontend/components/Items.tsx"
            )
            self.assertEqual(rows[0]["direct_calls"], "service.get")
            self.assertEqual(rows[1]["frontend_literal_hints"], "")
            (api / "duplicate.py").write_text(
                (api / "app.py").read_text(), encoding="utf-8"
            )
            with self.assertRaisesRegex(ValueError, "Duplicate route binding"):
                _INVENTORY.inventory(root)


if __name__ == "__main__":
    unittest.main()
