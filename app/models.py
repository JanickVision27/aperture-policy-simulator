from typing import Optional

from pydantic import BaseModel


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
    """Payload for policy evaluation and artifact download requests.

    Division requests are authenticated implicitly through their `company_id`
    context; no secret key is required.
    """

    company_id: str
    package_id: str
    evaluation_date: Optional[str] = "2026-04-15"


class ModeUpdateRequest(BaseModel):
    """Payload for dynamically toggling a company's enforcement mode."""

    company_id: str
    mode: str


class RepositoryUpdateRequest(BaseModel):
    """Payload for assigning authorized Artifactory remote repositories."""

    company_id: str
    repositories: list[str]
