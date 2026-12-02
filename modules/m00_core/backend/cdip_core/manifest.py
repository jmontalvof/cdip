"""Typed views over the module catalog and module manifests (core.module-manifest@1.0.0)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Runtime(_Strict):
    service: str
    base_url: str | None = None
    liveness_path: str
    readiness_path: str
    metrics_path: str


class DataOwnership(_Strict):
    owns_schemas: list[str]
    owns_buckets: list[str]


class ProvidedContract(_Strict):
    name: str
    version: str
    path: str


class Contracts(_Strict):
    provides: list[ProvidedContract]
    consumes: list[str]


class Events(_Strict):
    publishes: list[str]
    subscribes: list[str]


class ModuleManifest(_Strict):
    manifest_version: Literal[1]
    id: str
    slug: str
    name: str
    version: str
    description: str = ""
    criticality: Literal["critical", "high", "medium", "low"]
    package: str
    runtime: Runtime
    data: DataOwnership
    contracts: Contracts
    capabilities: list[str]
    events: Events

    @property
    def directory_name(self) -> str:
        return f"{self.id.lower()}_{self.slug.replace('-', '_')}"


class CatalogEntry(_Strict):
    id: str = Field(pattern=r"^M[0-9]{2}$")
    slug: str
    name: str
    status: Literal["implemented", "planned"]
    reserved_namespace: str = Field(pattern=r"^[a-z][a-z0-9]*$")


class ModuleCatalog(_Strict):
    catalog_version: Literal[1]
    modules: list[CatalogEntry]

    def get(self, module_id: str) -> CatalogEntry | None:
        return next((m for m in self.modules if m.id == module_id), None)

    def namespace_owner(self, namespace: str) -> str | None:
        return next((m.id for m in self.modules if m.reserved_namespace == namespace), None)

    @classmethod
    def load(cls, path: Path) -> "ModuleCatalog":
        catalog = cls.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        ids = [m.id for m in catalog.modules]
        namespaces = [m.reserved_namespace for m in catalog.modules]
        if len(set(ids)) != len(ids) or len(set(namespaces)) != len(namespaces):
            raise ValueError("catalog contains duplicate module ids or namespaces")
        return catalog
