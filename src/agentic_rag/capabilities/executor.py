"""Shared, bounded capability execution for HTTP callers and Agent tools."""

import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from time import perf_counter
from traceback import extract_tb
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from agentic_rag.capabilities.contracts import (
    CapabilityError,
    CapabilityExecution,
    CapabilityRegistration,
    ExecutionContext,
)
from agentic_rag.capabilities.model_scope import current_business_model
from agentic_rag.contracts import Principal, ToolTrace

logger = logging.getLogger(__name__)


class CapabilityExecutor:
    """Own the capability catalog, validation, concurrency and execution deadline.

    Register only configured implementations. Queue waiting counts against the
    timeout. Calls are not automatically retried: an upstream run may have
    already created artifacts or consumed model tokens. Trace sinks are trusted
    host callbacks and must not raise; they never receive caller credentials.
    """

    def __init__(
        self,
        registrations: Sequence[CapabilityRegistration],
        *,
        timeout_seconds: float = 120,
        max_concurrency: int = 4,
    ) -> None:
        if timeout_seconds <= 0 or max_concurrency < 1:
            raise ValueError("execution timeout and concurrency must be positive")
        self._registrations = {item.name: item for item in registrations}
        if len(self._registrations) != len(registrations):
            raise ValueError("duplicate capability registration")
        self._timeout = timeout_seconds
        self._semaphore = asyncio.Semaphore(max_concurrency)

    def registrations(self) -> tuple[CapabilityRegistration, ...]:
        """Return configured capabilities in registration order."""

        return tuple(self._registrations.values())

    def configure(self, name: str, registration: CapabilityRegistration | None) -> None:
        """Update one server-owned dynamic capability; in-flight calls retain their handler.

        Configuration services must authorize the mutation and their handlers
        must recheck current account access before returning protected output.
        """
        if registration is None:
            self._registrations.pop(name, None)
        elif registration.name != name:
            raise ValueError("Capability registration name does not match")
        else:
            self._registrations[name] = registration

    async def execute(
        self,
        name: str,
        arguments: Mapping[str, Any],
        principal: Principal,
        *,
        run_id: str | None = None,
        trace_sink: Callable[[ToolTrace], None] | None = None,
    ) -> CapabilityExecution:
        """Validate and execute one capability using a host-authenticated identity.

        Raises CapabilityError for unknown names, invalid inputs, provider
        failures or timeout. Cancellation propagates after recording a trace.
        Validation failures do not echo submitted values in public errors.
        """

        started_at = perf_counter()
        try:
            selected_model = current_business_model(principal).model_connection_id
        except CapabilityError as error:
            if error.code != "not_configured":
                raise
            selected_model = None
        context = ExecutionContext(
            principal, run_id or f"run_{uuid4().hex}", selected_model
        )
        registration = self._registrations.get(name)
        request = None
        error: CapabilityError | None = None
        status = "error"
        evidence_ids: tuple[str, ...] = ()
        try:
            if registration is None:
                raise CapabilityError("unknown_capability", "Unknown capability")
            try:
                request = registration.input_model.model_validate(arguments)
            except ValidationError as exc:
                raise CapabilityError(
                    "invalid_input", "Invalid capability arguments"
                ) from exc
            async with asyncio.timeout(self._timeout):
                async with self._semaphore:
                    output = await registration.handler(request, context)
            status = output.status
            evidence_ids = tuple(item.id for item in output.evidence)
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except TimeoutError:
            status = "timeout"
            error = CapabilityError("timeout", "Capability execution timed out")
        except CapabilityError as exc:
            error = exc
        except Exception as exc:
            # Keep provider payloads, credentials and submitted arguments out of logs.
            # Class names and code locations identify failures consumed by tool callers.
            logger.error(
                "Capability %s failed (%s); locations=%s; cause=%s",
                name,
                type(exc).__name__,
                " > ".join(
                    f"{Path(frame.filename).name}:{frame.name}:{frame.lineno}"
                    for frame in extract_tb(exc.__traceback__)
                ),
                type(exc.__cause__).__name__ if exc.__cause__ else None,
            )
            error = CapabilityError("provider_error", "Capability provider failed")
            raise error from exc
        finally:
            trace = ToolTrace(
                tool_name=name,
                input=request.model_dump(mode="json") if request is not None else {},
                status=status,
                evidence_ids=evidence_ids,
                error=str(error) if error else None,
                latency_ms=(perf_counter() - started_at) * 1000,
                metadata={
                    "run_id": context.run_id,
                    "invocation_id": f"call_{uuid4().hex}",
                    "error_code": error.code if error else None,
                    "retryable": error.retryable if error else False,
                },
            )
            if error is not None:
                error.run_id = context.run_id
                error.trace = trace
            if trace_sink is not None:
                trace_sink(trace)
        if error is not None:
            raise error
        return CapabilityExecution(context.run_id, name, output, trace)
