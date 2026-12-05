"""Task memory records and typed checkpoint input shared by tools and API."""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field


def require_text(value: str) -> str:
    """Reject blank text while retaining original whitespace."""
    if not value.strip():
        raise ValueError("text must not be blank")
    return value


NonBlankText = Annotated[str, AfterValidator(require_text)]
Criterion = Annotated[NonBlankText, Field(max_length=350)]
Reference = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
TaskStatus = Literal["active", "awaiting_review", "completed"]


class MemoryInput(BaseModel):
    """Reject unknown changes and preserve the meaningful text as submitted."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class TaskDefinition(MemoryInput):
    """The user's objective and the conditions that must be checked to finish."""

    model_config = ConfigDict(str_strip_whitespace=False)

    goal: NonBlankText = Field(max_length=4500)
    constraints: str = Field(default="", max_length=2000)
    criteria: tuple[Criterion, ...] = Field(min_length=1, max_length=8)


class Handoff(MemoryInput):
    """Bounded work notes for the next clean window, with archive references."""

    summary: str = Field(min_length=1, max_length=1400)
    next_step: str = Field(min_length=1, max_length=500)
    blockers: str = Field(default="", max_length=500)
    references: tuple[Reference, ...] = Field(default=(), max_length=12)
    ready_for_review: bool = False


class TaskReview(BaseModel):
    """A trusted caller's check of the candidate at a specific revision."""

    revision: int
    output_id: Reference
    verified: tuple[bool, ...]
    notes: str


class TaskMemory(BaseModel):
    """The conversation state. Each accepted transition advances its revision."""

    id: Reference
    revision: int = 0
    status: TaskStatus = "active"
    definition: TaskDefinition
    handoff: Handoff | None = None
    guidance: str = ""
    last_review: TaskReview | None = None
    output_id: Reference | None = None
    last_run_id: str | None = None
    review_deferred: bool = False


class ArchiveEntry(BaseModel):
    """A discoverable reference to content captured during the conversation."""

    id: Reference
    kind: str
    label: str


class ArchivePage(BaseModel):
    """A bounded content page. Pass next_offset to read the following page."""

    entry: ArchiveEntry
    text: str
    next_offset: int | None
