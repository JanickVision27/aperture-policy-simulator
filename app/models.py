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
