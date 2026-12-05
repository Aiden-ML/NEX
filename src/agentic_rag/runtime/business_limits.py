"""Deployment-owned deadlines for upstream research, capabilities and Agent turns."""

import math
import os
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class BusinessLimits:
    """Keep existing defaults; allow hosts to budget for long research reports.

    Each deadline includes its layer's waiting time. A capability or Agent can
    expire before its upstream operation; increasing a deadline does not cancel
    remote work or increase model output limits. Values are finite positive
    seconds, read only from trusted deployment environment variables.
    """

    capability_timeout_seconds: float = 120
    agent_timeout_seconds: float = 180
    pipeshub_timeout_seconds: float = 110

    @classmethod
    def from_env(cls) -> "BusinessLimits":
        """Reject malformed, nonfinite and nonpositive deadlines before startup."""

        values = {}
        for name, default in (
            ("capability_timeout_seconds", 120),
            ("agent_timeout_seconds", 180),
            ("pipeshub_timeout_seconds", 110),
        ):
            variable = f"AGENTIC_RAG_{name.upper()}"
            try:
                value = float(os.getenv(variable, str(default)))
            except ValueError:
                raise ValueError(
                    f"{variable} must be finite positive seconds"
                ) from None
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{variable} must be finite positive seconds")
            values[name] = value
        return cls(**values)
