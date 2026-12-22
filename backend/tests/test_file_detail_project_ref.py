"""Datei-Detail 1.19 (Design Nr. 101): Verknüpfung «Projekt» in den Datei-Metadaten.

Nur Titel/Nummer eines Projekts, das die Person sieht (Feature, Kreis, Stufe), und nur im eigenen
Mandanten. Nur erfundene Testdaten; läuft in der äusseren Testtransaktion (conftest.db).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.api.routes import files as file_routes
from app.api.routes import projects as project_routes
from app.core.permissions import P
from app.models.project_entities import Project
from app.schemas import project as sch
from app.schemas.files import StoredFileMetadata
from tests.factories import DEFAULT_TEST_FEATURES, make_app_user, make_current_user, make_tenant

FEATURES = DEFAULT_TEST_FEATURES | {"projects"}
MANAGE = frozenset({P.PROJECTS_READ.value, P.PROJECTS_MANAGE.value, P.MEETINGS_READ.value})


def _metadata() -> StoredFileMetadata:
    return StoredFileMetadata(
        id=uuid.uuid4(), original_name="Lagerplan.pdf", mime_type="application/pdf", file_size_bytes=10,
        created_at=datetime.now(timezone.utc), checksum_sha256=None, source="gallery_upload", ref_label="", ref_date=None,
        tags=[], origin_tag="Direkt hochgeladen", width=None, height=None, exif_taken_at=None, exif_camera=None,
        uploaded_by_name=None,
    )


@pytest.fixture
def setup(db):
    tenant = make_tenant(db, "Datei Projekt Organisation")
    actor = make_app_user(db, email="fd-projekt@example.com", tenant_id=tenant.id, role_code="writer")
    boss = make_current_user(tenant.id, user_id=actor.id, permissions=MANAGE, features=FEATURES, max_classification=2)
    boss.mfa_verified = True
    open_project = project_routes.create_project(sch.ProjectCreate(title="Sommerlager"), db=db, user=boss)
    secret_project = project_routes.create_project(sch.ProjectCreate(title="Personal", classification=2), db=db, user=boss)
    ids = {
        row.public_id: row.id
        for row in db.execute(select(Project.public_id, Project.id).where(Project.tenant_id == tenant.id))
    }
    return tenant, actor, boss, ids[open_project.id], ids[secret_project.id], open_project


def test_visible_project_is_named(db, setup):
    tenant, _actor, boss, open_id, _secret_id, open_project = setup
    stored = SimpleNamespace(project_id=open_id, tenant_id=tenant.id)
    result = file_routes._with_project(db, boss, stored, _metadata())
    assert result.project is not None
    assert result.project.id == open_project.id and result.project.title == "Sommerlager"
    assert result.project.number == open_project.number


def test_hidden_project_or_missing_feature_or_foreign_tenant_gives_nothing(db, setup):
    tenant, actor, _boss, open_id, secret_id, _open_project = setup
    internal = make_current_user(tenant.id, user_id=actor.id, permissions=MANAGE, features=FEATURES, max_classification=1)
    assert file_routes._with_project(db, internal, SimpleNamespace(project_id=secret_id, tenant_id=tenant.id), _metadata()).project is None
    no_feature = make_current_user(tenant.id, user_id=actor.id, permissions=MANAGE, features=DEFAULT_TEST_FEATURES, max_classification=2)
    assert file_routes._with_project(db, no_feature, SimpleNamespace(project_id=open_id, tenant_id=tenant.id), _metadata()).project is None
    other = make_tenant(db, "Fremde Organisation")
    foreign = make_current_user(other.id, user_id=actor.id, permissions=MANAGE, features=FEATURES, max_classification=2)
    assert file_routes._with_project(db, foreign, SimpleNamespace(project_id=open_id, tenant_id=tenant.id), _metadata()).project is None
    assert file_routes._with_project(db, internal, SimpleNamespace(project_id=None, tenant_id=tenant.id), _metadata()).project is None
