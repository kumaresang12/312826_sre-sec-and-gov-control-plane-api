from enum import Enum
from typing import Annotated, Literal, Union
from pydantic import BaseModel, ConfigDict, Field, field_validator


class ControlFrequency(str, Enum):
    every_build = "every_build"
    every_release = "every_release"
    quarterly = "quarterly"
    annual = "annual"


class ListControlsParams(BaseModel):
    model_config = ConfigDict(extra="forbid")  # forbid unexpected query parameters
    control_set: str | None = None
    owner: str | None = None
    frequency: ControlFrequency | None = None
    enabled: bool = True      # default True — inactive controls are hidden unless caller passes enabled=false
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=50, ge=1, le=200)


class GetControlParams(BaseModel):
    model_config = ConfigDict(extra="forbid")  # forbid unexpected query parameters


class RequiredAuditEventEvidence(BaseModel):
    type: Literal["audit_event"]
    pattern: str
    filter: dict[str, str | list[str] | None] | None = None
    description: str | None = None
    filename: str

    @field_validator("filter")
    @classmethod
    def restrict_list_values_to_reason_code(
        cls, v: dict[str, str | list[str] | None] | None
    ) -> dict[str, str | list[str] | None] | None:
        # Only reason_code is interpreted as a list downstream; reject list
        # values on any other key to prevent silent no-op filters.
        if v is None:
            return v
        for key, value in v.items():
            if isinstance(value, list) and key != "reason_code":
                raise ValueError(
                    f"List values are only supported for 'reason_code'; "
                    f"got a list for key '{key}'."
                )
        return v


class RequiredPolicyEvidence(BaseModel):
    type: Literal["policy"]
    path: str
    filename: str
    description: str | None = None


RequiredEvidence = Annotated[
    Union[RequiredAuditEventEvidence, RequiredPolicyEvidence],
    Field(discriminator="type")
]


class ControlDefinition(BaseModel):
    control_id: str
    title: str
    statement: str
    required_tests: list[str] = Field(default_factory=list)
    required_evidence: list[RequiredEvidence] = Field(default_factory=list)
    frequency: ControlFrequency
    owner: str
    enabled: bool

    @field_validator("required_tests", "required_evidence", mode="before")
    @classmethod
    def coerce_none_to_list(cls, v):
        return v if v is not None else []


class Pagination(BaseModel):
    page: int
    page_size: int
    total_count: int
    total_pages: int


class ControlListResponse(BaseModel):
    controls: list[ControlDefinition]
    pagination: Pagination
