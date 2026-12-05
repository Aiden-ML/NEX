"""Advance or review a task across fresh Agent windows."""

from collections.abc import Awaitable, Callable
from uuid import uuid4

from fast_agent.types import LlmStopReason

from agentic_rag.agent.service import AgentExecution, AgentWindow
from agentic_rag.contracts import Principal
from agentic_rag.long_horizon.context import LongHorizonContext
from agentic_rag.long_horizon.contracts import TaskDefinition, TaskMemory, TaskReview
from agentic_rag.long_horizon.store import TaskArchiveError, TaskConflict, TaskStore

WindowRunner = Callable[[AgentWindow, Principal], Awaitable[AgentExecution]]


class LongHorizonService:
    """Own revision, handoff and completion rules independently of business tools."""

    def __init__(self, store: TaskStore, run_window: WindowRunner) -> None:
        self.store = store
        self._run_window = run_window

    def create(self, principal: Principal, definition: TaskDefinition) -> TaskMemory:
        """Create a new conversation with the user's exact task definition."""

        return self.store.create(
            principal, TaskMemory(id=uuid4().hex, definition=definition)
        )

    def add_guidance(
        self, principal: Principal, task_id: str, revision: int, message: str
    ) -> TaskMemory:
        """Append ordered user guidance and invalidate a pending review candidate."""

        self.store.get(principal, task_id)
        with self.store.lock(task_id):
            memory = self._at_revision(principal, task_id, revision)
            if memory.status == "completed":
                raise TaskConflict("conversation is already completed")
            guidance = "\n\n".join(filter(None, (memory.guidance, message)))
            if len(guidance) > 6500:
                raise ValueError("active user guidance exceeds the window limit")
            return self.store.save(
                memory.model_copy(update={"guidance": guidance, "status": "active"}),
                kind="user",
                label="user guidance",
                text=message,
            )

    async def advance(
        self,
        principal: Principal,
        task_id: str,
        revision: int,
        max_windows: int,
        *,
        allow_review: bool = True,
    ) -> TaskMemory:
        """Commit each valid handoff, deferring review on preparation-only runs."""

        if not 1 <= max_windows <= 3:
            raise ValueError("max_windows must be between 1 and 3")
        self.store.get(principal, task_id)
        with self.store.lock(task_id):
            memory = self._at_revision(principal, task_id, revision)
            if memory.status != "active":
                raise TaskConflict("conversation is not ready to run")
            for _ in range(max_windows):
                memory = await self._advance_window(principal, memory, allow_review)
                if memory.status == "awaiting_review":
                    break
            return memory

    def review(
        self,
        principal: Principal,
        task_id: str,
        revision: int,
        verified: tuple[bool, ...],
        notes: str,
    ) -> TaskMemory:
        """Record independent, ordered criterion checks for the exact candidate."""

        self.store.get(principal, task_id)
        with self.store.lock(task_id):
            memory = self._at_revision(principal, task_id, revision)
            if memory.status != "awaiting_review" or memory.output_id is None:
                raise TaskConflict("conversation has no candidate to review")
            if len(verified) != len(memory.definition.criteria):
                raise ValueError("review must check each acceptance criterion")
            can_complete = all(verified)
            if not can_complete and not notes:
                raise ValueError("review feedback is required for failed criteria")
            review = TaskReview(
                revision=revision,
                output_id=memory.output_id,
                verified=verified,
                notes=notes,
            )
            return self.store.save(
                memory.model_copy(
                    update={
                        "status": "completed" if can_complete else "active",
                        "last_review": review,
                    }
                ),
                kind="review",
                label="criterion verification",
                text=review.model_dump_json(),
            )

    def _at_revision(
        self, principal: Principal, task_id: str, revision: int
    ) -> TaskMemory:
        memory = self.store.get(principal, task_id)
        if memory.revision != revision:
            raise TaskConflict("conversation revision has changed")
        return memory

    async def _advance_window(
        self, principal: Principal, memory: TaskMemory, allow_review: bool
    ) -> TaskMemory:
        context = LongHorizonContext(self.store, memory)
        execution = await self._run_window(
            context.build(allow_review=allow_review), principal
        )
        if context.archive_error:
            raise TaskArchiveError(context.archive_error)
        handoff = context.proposal
        if handoff is None or execution.response.stop_reason not in (
            LlmStopReason.END_TURN,
            LlmStopReason.STOP_SEQUENCE,
        ):
            self.store.append(
                memory.id,
                "uncommitted_output",
                execution.run_id,
                execution.response.answer,
            )
            raise TaskConflict("window ended without a validated handoff")
        review_deferred = handoff.ready_for_review and not allow_review
        if review_deferred:
            handoff = handoff.model_copy(update={"ready_for_review": False})
        return self.store.save(
            memory.model_copy(
                update={
                    "handoff": handoff,
                    "status": "awaiting_review"
                    if handoff.ready_for_review
                    else "active",
                    "last_run_id": execution.run_id,
                    "review_deferred": review_deferred,
                }
            ),
            kind="assistant",
            label=execution.run_id,
            text=execution.response.answer,
        )
