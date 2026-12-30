from typing import Dict, List, Optional

from pydantic import AliasChoices, BaseModel, Field


class PackageMetadata(BaseModel):
    id: str
    name: str
    version: str
    release_date: str
    release_type: str
    license: str
    publisher: str
    repository_url: str
    # Repository-browser metadata is optional so the original seven-package
    # catalog and its API consumers remain compatible.
    repository_id: Optional[str] = None
    package_type: Optional[str] = None
    size_bytes: Optional[int] = None
    dependencies: List[Dict[str, str]] = Field(default_factory=list)
    versions: List[str] = Field(default_factory=list)
    sample: bool = False
    source_package_id: Optional[str] = None
    source_repository_id: Optional[str] = None


class EvaluationRequest(BaseModel):
    """Payload for policy evaluation and artifact download requests.

    Division requests are authenticated implicitly through their `company_id`
    context; no secret key is required. `repository_id` is optional for legacy
    callers and is accepted as `repository` as well for browser clients.
    """

    company_id: str
    package_id: str
    evaluation_date: Optional[str] = "2026-04-15"
    repository_id: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("repository_id", "repository"),
    )


class ModeUpdateRequest(BaseModel):
    """Payload for dynamically toggling a company's enforcement mode."""

    company_id: str
    mode: str


class RepositoryUpdateRequest(BaseModel):
    """Payload for assigning authorized Artifactory remote repositories."""

    company_id: str
    repositories: list[str]
