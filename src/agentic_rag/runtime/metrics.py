"""Small dependency-free Prometheus exposition registry for the API."""

from __future__ import annotations

import threading
from collections import defaultdict
from http import HTTPMethod

_HTTP_METHODS = frozenset(method.value for method in HTTPMethod)


class MetricsRegistry:
    """Collect low-cardinality HTTP counters and latency summaries."""

    def __init__(self, *, service: str = "agentic-rag", version: str = "0.1.0") -> None:
        self._service = service
        self._version = version
        self._lock = threading.Lock()
        self._request_count: defaultdict[tuple[str, str], int] = defaultdict(int)
        self._duration_sum: defaultdict[str, float] = defaultdict(float)
        self._duration_count: defaultdict[str, int] = defaultdict(int)

    def record_request(
        self, method: str, status_code: int, duration_seconds: float
    ) -> None:
        """Record one request and group extension methods under OTHER."""

        method = method.upper()
        if method not in _HTTP_METHODS:
            method = "OTHER"
        status = str(status_code)
        with self._lock:
            self._request_count[(method, status)] += 1
            self._duration_sum[method] += max(duration_seconds, 0.0)
            self._duration_count[method] += 1

    def render(self) -> str:
        """Render a stable Prometheus text exposition without user data."""

        with self._lock:
            request_count = dict(self._request_count)
            duration_sum = dict(self._duration_sum)
            duration_count = dict(self._duration_count)
        lines = [
            "# HELP agentic_rag_build_info Service build information.",
            "# TYPE agentic_rag_build_info gauge",
            f'agentic_rag_build_info{{service="{self._service}",version="{self._version}"}} 1',
            "# HELP agentic_rag_http_requests_total Total HTTP requests.",
            "# TYPE agentic_rag_http_requests_total counter",
        ]
        for (method, status), count in sorted(request_count.items()):
            lines.append(
                f'agentic_rag_http_requests_total{{method="{method}",status="{status}"}} {count}'
            )
        lines.extend(
            [
                "# HELP agentic_rag_http_request_duration_seconds_sum HTTP request duration sum.",
                "# TYPE agentic_rag_http_request_duration_seconds_sum counter",
            ]
        )
        for method, value in sorted(duration_sum.items()):
            lines.append(
                f'agentic_rag_http_request_duration_seconds_sum{{method="{method}"}} {value:.9f}'
            )
        lines.extend(
            [
                "# HELP agentic_rag_http_request_duration_seconds_count HTTP request count used by duration summary.",
                "# TYPE agentic_rag_http_request_duration_seconds_count counter",
            ]
        )
        for method, value in sorted(duration_count.items()):
            lines.append(
                f'agentic_rag_http_request_duration_seconds_count{{method="{method}"}} {value}'
            )
        return "\n".join(lines) + "\n"
