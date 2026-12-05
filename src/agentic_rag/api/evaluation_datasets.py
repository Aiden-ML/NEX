"""Draft-edit and version-fork endpoints preserving historical evaluation references."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from agentic_rag.contracts import Principal
from agentic_rag.runtime.evaluation_datasets import DatasetConflict


class ForkInput(BaseModel):
    """A higher version; name, case identity and parent are derived server-side."""

    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1, le=2147483647, strict=True)


class CaseEditInput(BaseModel):
    """Editable draft contents and the dataset's last observed revision."""

    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0, strict=True)
    prompt: str = Field(min_length=1, max_length=20000)
    expected_answer: str = Field(default="", max_length=20000)
    expected_evidence_ids: tuple[str, ...] = Field(default=(), max_length=100)


def create_dataset_versions_router(datasets, principal_dependency):
    """Authorize using the same evaluation principal as existing dataset creation."""
    router = APIRouter(prefix="/v1/evaluations/datasets", tags=["evaluation-datasets"])
    Caller = Annotated[Principal, Depends(principal_dependency)]

    @router.post("/{dataset_id}/versions", status_code=201)
    def fork(dataset_id: str, payload: ForkInput, principal: Caller):
        try:
            return datasets.fork(principal, dataset_id, payload.version)
        except DatasetConflict as error:
            raise HTTPException(409, str(error)) from error

    @router.put("/{dataset_id}/cases/{case_id}")
    def edit(dataset_id: str, case_id: str, payload: CaseEditInput, principal: Caller):
        try:
            return datasets.edit_case(
                principal, dataset_id, case_id, **payload.model_dump()
            )
        except DatasetConflict as error:
            raise HTTPException(409, str(error)) from error

    return router
