"""Projects and project dashboards."""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from .common import (
    ApiDocumentModel,
    ApiId,
)
from .families import (
    FamilyOut,
)


class ProjectCreate(BaseModel):
    name: str
    description: Optional[str] = None
    species_id: str
    assembly_id: str
    # The project's members. Each is an analyst, who reads and changes the project's
    # records, unless reader_user_ids names them: a reader only reads them.
    user_ids: List[str] = Field(default_factory=list)
    reader_user_ids: List[str] = Field(default_factory=list)


class ProjectUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    species_id: Optional[str] = None
    assembly_id: Optional[str] = None
    user_ids: Optional[List[str]] = None
    # The readers among the members; omitted, each member keeps their level and a member
    # added is an analyst.
    reader_user_ids: Optional[List[str]] = None


class ProjectOut(ApiDocumentModel):
    name: str
    description: Optional[str] = None
    species_id: ApiId
    assembly_id: ApiId
    user_ids: List[ApiId] = Field(default_factory=list)
    # The members who are readers in the project; the other members are analysts.
    reader_user_ids: List[ApiId] = Field(default_factory=list)
    # The caller's own access: True when they are a reader in the project, so they may read
    # its records but change none.
    read_only: bool = False
    metadata: Dict[str, Any] = Field(default_factory=dict)


class ProjectDashboardOut(ProjectOut):
    species_name: Optional[str] = None
    assembly_name: Optional[str] = None
    assembly_version: Optional[str] = None
    # Inside the validated scope (VALIDATED_ASSEMBLIES)? Drives the "not validated for
    # clinical use" label on family and report pages (TF-06 H12).
    assembly_validated: bool = False
    families: List[FamilyOut] = Field(default_factory=list)
    samples: List[str] = Field(default_factory=list)


class ProjectSummaryOut(BaseModel):
    """A project as its pickers, the breadcrumbs and a family page's reference read it: no
    members, metadata or families (``ProjectDashboardOut`` carries those)."""

    id: ApiId
    name: str
    species_name: str
    assembly_id: ApiId
    assembly_name: str
    assembly_version: str
    # Inside the validated scope (VALIDATED_ASSEMBLIES), as on ProjectDashboardOut.
    assembly_validated: bool
    # The caller's own access, as on ProjectOut.
    read_only: bool


class ProjectsUpdate(BaseModel):
    project_ids: List[str] = Field(default_factory=list)
