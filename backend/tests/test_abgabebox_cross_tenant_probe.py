"""Regressionstest Mandantentrennung: die Rolle hocx_abgabebox sieht mit dem Link eines Mandanten auf keiner lesbaren Tabelle Zeilen
eines anderen Mandanten (RLS-Lücken bei neu hinzugekommenen Tabellen)."""
from __future__ import annotations

import pytest
from psycopg.errors import InsufficientPrivilege
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from app.models.entities import StoredFile
from app.schemas.submission import SubmissionLinkCreate
from app.services.submission_link_service import SubmissionLinkService
from tests.factories import make_tenant


@pytest.mark.owner_setup(reason="wechselt per SET LOCAL SESSION AUTHORIZATION auf die Laufzeitrolle hocx_abgabebox")
def test_abgabebox_role_reads_no_foreign_tenant_rows(db):
    tenant, other = make_tenant(db), make_tenant(db)
    link = SubmissionLinkService().create_link(db, SubmissionLinkCreate(name="Eltern"), tenant_id=tenant.id)
    db.add(StoredFile(tenant_id=other.id, original_name="b.pdf", mime_type="application/pdf", storage_path="u/b.pdf", file_size_bytes=2))
    db.flush()
    connection = db.connection()
    tables = [
        row[0]
        for row in connection.execute(
            text(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'tenant_id' AND NOT a.attisdropped "
                "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') "
                "AND has_any_column_privilege('hocx_abgabebox', c.oid, 'SELECT') ORDER BY 1"
            )
        )
    ]
    assert "stored_file" in tables
    assert connection.execute(text("SELECT count(*) FROM public.stored_file WHERE tenant_id = :o"), {"o": other.id}).scalar() == 1  # Kontrolle: ohne Rolle sichtbar
    leaks = []
    own = {
        table: connection.execute(text(f'SELECT count(*) FROM public."{table}" WHERE tenant_id = :t'), {"t": tenant.id}).scalar()  # sql-ok: Tabellenname aus information_schema
        for table in tables
    }
    connection.execute(text("SET LOCAL SESSION AUTHORIZATION hocx_abgabebox"))
    connection.execute(text("SELECT set_config('app.abgabebox_link', :t, true)"), {"t": link.token})
    for table in tables:
        connection.execute(text("SAVEPOINT probe"))
        try:
            total = connection.execute(text(f'SELECT count(*) FROM public."{table}"')).scalar()  # sql-ok: Tabellenname aus information_schema
            if total > own[table]:
                leaks.append((table, total, own[table]))
        except ProgrammingError as exc:
            if not isinstance(exc.orig, InsufficientPrivilege):
                raise
            # Spaltenrecht fehlt: nichts lesbar
        finally:
            connection.execute(text("ROLLBACK TO SAVEPOINT probe"))
    assert not leaks, leaks
