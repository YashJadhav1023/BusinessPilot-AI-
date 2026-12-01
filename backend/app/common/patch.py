"""Base model for PATCH bodies.

In a PATCH, a missing key means "leave unchanged" and null means "clear the value".
Fields listed in `not_nullable` map to NOT NULL columns, so an explicit null is a
validation error (422) rather than a database error (500).
"""

from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, model_validator


class PatchModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    not_nullable: ClassVar[tuple[str, ...]] = ()

    @model_validator(mode="before")
    @classmethod
    def _refuse_null_for_required(cls, data: Any) -> Any:
        if isinstance(data, dict):
            bad = [k for k in cls.not_nullable if k in data and data[k] is None]
            if bad:
                raise ValueError(f"These fields cannot be null: {', '.join(bad)}")
        return data
