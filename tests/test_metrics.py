import unittest

from agentic_rag.runtime.metrics import MetricsRegistry


class MetricsRegistryTests(unittest.TestCase):
    def test_render_contains_low_cardinality_request_metrics(self):
        registry = MetricsRegistry()
        registry.record_request("get", 200, 0.125)
        registry.record_request("GET", 200, 0.075)

        rendered = registry.render()

        self.assertIn(
            'agentic_rag_build_info{service="agentic-rag",version="0.1.0"} 1', rendered
        )
        self.assertIn(
            'agentic_rag_http_requests_total{method="GET",status="200"} 2', rendered
        )
        self.assertIn(
            'agentic_rag_http_request_duration_seconds_count{method="GET"} 2', rendered
        )
        self.assertNotIn("request_id", rendered)

    def test_extension_methods_share_one_series(self):
        registry = MetricsRegistry()
        registry.record_request("PROPFIND", 405, 0.125)
        registry.record_request("REPORT", 405, 0.125)
        registry.record_request("OPTIONS", 204, 0.125)

        rendered = registry.render()
        self.assertNotIn("PROPFIND", rendered)
        self.assertNotIn('method="REPORT"', rendered)
        self.assertIn(
            'agentic_rag_http_requests_total{method="OTHER",status="405"} 2', rendered
        )
        self.assertIn(
            'agentic_rag_http_request_duration_seconds_count{method="OTHER"} 2',
            rendered,
        )
        self.assertIn(
            'agentic_rag_http_requests_total{method="OPTIONS",status="204"} 1', rendered
        )


if __name__ == "__main__":
    unittest.main()
