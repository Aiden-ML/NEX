"""Resolve explicit chat references and prepare private attachments."""

from hashlib import sha256
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agentic_rag.contracts import Evidence, Principal
from agentic_rag.data_platform.cleaning import StandardTextCleaner
from agentic_rag.data_platform.contracts import RawObject
from agentic_rag.data_platform.parsing import ParseLimits, StandardDocumentParser
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.long_horizon.contracts import Reference
from agentic_rag.persistence.chat_files import ChatFile, ChatFiles

ATTACHMENT_BYTES = 2 * 1024 * 1024
_REFERENCE_CHARS = 1500
_MAX_REFERENCES = 4
DocumentVersionID = Annotated[str, Field(min_length=1, max_length=160)]


class ChatTurnInput(BaseModel):
    """A message with authorized references and optional explicit skill selection.

    None uses the enabled visible skill catalog; an empty skill list disables
    automatic selection for this turn. Ownership never comes from client fields.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    message: str = Field(default="", max_length=20000)
    document_version_ids: tuple[DocumentVersionID, ...] = Field(
        default=(), max_length=_MAX_REFERENCES
    )
    attachment_ids: tuple[Reference, ...] = Field(
        default=(), max_length=_MAX_REFERENCES
    )
    skill_ids: (
        tuple[Annotated[str, Field(pattern=r"^skill_[a-f0-9]{32}$")], ...] | None
    ) = Field(default=None, max_length=10)

    model_connection_id: (
        Annotated[str, Field(pattern=r"^(model_[a-f0-9]{32}|deployment)$")] | None
    ) = None
    mcp_ids: tuple[Annotated[str, Field(pattern=r"^mcp_[a-f0-9]{32}$")], ...] | None = (
        Field(default=None, max_length=10)
    )
    subagent_ids: (
        tuple[Annotated[str, Field(pattern=r"^subagent_[a-f0-9]{32}$")], ...] | None
    ) = Field(default=None, max_length=10)
    execution_permission: Literal["read_only", "confirm_write", "auto_write"] = (
        "confirm_write"
    )

    @model_validator(mode="after")
    def validate_turn(self):
        """Require a message or a reference and bound the combined number of references."""

        total = len(self.document_version_ids) + len(self.attachment_ids)
        if total > _MAX_REFERENCES:
            raise ValueError("a turn can contain at most four references")
        if not self.message and not total:
            raise ValueError("a turn requires a message or a reference")
        return self


class ChatReferences:
    """Resolve references in the current user and chat scope before inference."""

    def __init__(self, data: DataPlatformService, files: ChatFiles) -> None:
        self.data = data
        self.files = files
        self._parser = StandardDocumentParser(ParseLimits(max_bytes=ATTACHMENT_BYTES))
        self._cleaner = StandardTextCleaner()

    def upload(
        self,
        principal: Principal,
        chat_id: str,
        name: str,
        content_type: str,
        content: bytes,
    ) -> ChatFile:
        """Parse and clean an attachment while retaining the owner's original."""

        if not name.strip() or any(ord(char) < 32 for char in name):
            raise ValueError("invalid attachment name")
        mime = self._parser.validate_input(content, content_type)
        raw = RawObject(
            "",
            principal.tenant_id,
            chat_id,
            name,
            mime,
            content,
            sha256(content).hexdigest(),
        )
        sections = self._parser.parse(raw).sections
        cleaned = [
            self._cleaner.clean(section.text).text
            for section in sections
            if section.text.strip()
        ]
        if not cleaned:
            raise ValueError("attachment does not contain readable text")
        return self.files.save(
            principal,
            chat_id,
            name=name,
            content_type=mime,
            original=content,
            text="\n\n".join(cleaned)[: _REFERENCE_CHARS + 1],
        )

    def resolve(
        self, principal: Principal, chat_id: str, turn: ChatTurnInput
    ) -> tuple[Evidence, ...]:
        """Return bounded, citable text for the specified visible assets."""

        evidence = []
        for version_id in dict.fromkeys(turn.document_version_ids):
            version = self.data.get_chat_reference(principal, version_id)
            evidence.append(
                _evidence(version.id, version.name, version.cleaned_text, "document")
            )
        for file_id in dict.fromkeys(turn.attachment_ids):
            file, text = self.files.read(principal, chat_id, file_id, original=False)
            evidence.append(_evidence(file.id, file.name, str(text), "attachment"))
        return tuple(evidence)


def _evidence(identifier: str, name: str, text: str, kind: str) -> Evidence:
    if not text.strip():
        raise ValueError("reference does not contain readable text")
    return Evidence(
        identifier,
        name,
        text[:_REFERENCE_CHARS],
        metadata={"kind": kind, "truncated": len(text) > _REFERENCE_CHARS},
    )
