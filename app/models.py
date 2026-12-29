from typing import Optional

from pydantic import BaseModel


class AuthenticationError(Exception):
    """Raised when a division secret key is missing or invalid."""


class PackageMetadata(BaseModel):
    id: str
    name: str
    version: str
    release_date: str
    release_type: str
    license: str
    publisher: str
    repository_url: str


class EvaluationRequest(BaseModel):
    """Payload for policy evaluation and artifact download requests."""

    company_id: str
    package_id: str
    secret_key: Optional[str] = None
    evaluation_date: Optional[str] = "2026-04-15"


class ModeUpdateRequest(BaseModel):
    """Payload for dynamically toggling a company's enforcement mode."""

    company_id: str
    mode: str
