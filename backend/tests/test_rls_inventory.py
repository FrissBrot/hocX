"""RLS-Inventar aus dem PostgreSQL-Katalog (Security-Audit 2026-11-28, A-05/A-06; 1.12.1).

Jede Tabelle im Schema public (ohne Objekte von Extensions) muss eines erfüllen:

1. Sie hat eine Spalte tenant_id (bzw. einen Fremdschlüssel auf tenant, z. B. tenant_trust), RLS
   ist eingeschaltet, und mindestens eine Policy, die für hocx_app gilt (Rolle hocx_app oder
   PUBLIC), prüft den Mandantenkontext (hocx_rls_*).
2. Sie ist eine Untertabelle ohne tenant_id: RLS ist eingeschaltet, und eine für hocx_app geltende
   Policy liest eine Tabelle, auf die ein Fremdschlüssel der Tabelle zeigt (Elterntabelle). Die
   Elterntabelle ist selbst nach 1. oder 2. geschützt - nachweisbar bis zu einer Tabelle mit
   tenant_id (Ketten wie protocol_text -> protocol_element_block -> protocol_element -> protocol).
3. Sie steht mit Begründung in backend/rls_global_tables.json (Plattform, globale Referenzdaten,
   technische Tabellen).

Der Test liest nur den Katalog, nicht Migrationsdateien - neue Tabellen fallen damit sofort auf,
egal in welcher Migration sie entstehen."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from sqlalchemy import text

GLOBAL_LIST = Path(__file__).resolve().parents[1] / "rls_global_tables.json"

_CATALOG = text(
    """
    SELECT c.relname AS name,
           c.relrowsecurity AS rls,
           EXISTS (SELECT 1 FROM pg_attribute a
                    WHERE a.attrelid = c.oid AND a.attname = 'tenant_id' AND NOT a.attisdropped) AS has_tenant_id,
           COALESCE((
               SELECT json_agg(json_build_object(
                          'name', p.polname,
                          'app', (0 = ANY (p.polroles) OR 'hocx_app'::regrole::oid = ANY (p.polroles)),
                          'expr', COALESCE(pg_get_expr(p.polqual, p.polrelid), '') || ' '
                                  || COALESCE(pg_get_expr(p.polwithcheck, p.polrelid), '')))
                 FROM pg_policy p WHERE p.polrelid = c.oid), '[]'::json) AS policies,
           COALESCE((
               SELECT json_agg(DISTINCT k.confrelid::regclass::text)
                 FROM pg_constraint k WHERE k.conrelid = c.oid AND k.contype = 'f'), '[]'::json) AS parents
      FROM pg_class c
      JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
     WHERE c.relkind IN ('r', 'p')
       AND NOT c.relispartition
       AND NOT EXISTS (SELECT 1 FROM pg_depend d
                        WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')
    """
)


def load_catalog(db) -> list[dict]:
    rows = []
    for row in db.execute(_CATALOG).mappings():
        policies = row["policies"] if isinstance(row["policies"], list) else json.loads(row["policies"])
        parents = row["parents"] if isinstance(row["parents"], list) else json.loads(row["parents"])
        rows.append({**row, "policies": policies, "parents": [p.removeprefix("public.") for p in parents]})
    return rows


def load_global_list() -> dict[str, str]:
    return json.loads(GLOBAL_LIST.read_text(encoding="utf-8"))["tables"]


def _app_expressions(table: dict) -> list[str]:
    return [p["expr"] for p in table["policies"] if p["app"]]


def _reads(expr: str, parent: str) -> bool:
    return re.search(rf"\b(?:FROM|JOIN)\s+(?:public\.)?{re.escape(parent)}\b", expr) is not None


def classify(tables: list[dict], global_list: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """(geschützt: Tabelle -> Art, Lücken: Tabelle -> Grund)."""
    by_name = {t["name"]: t for t in tables}
    covered: dict[str, str] = {}
    for t in tables:
        if t["has_tenant_id"] and t["rls"] and any("hocx_rls_" in e for e in _app_expressions(t)):
            covered[t["name"]] = "tenant_id"
        # Mandanten-Spalten unter anderem Namen (tenant_trust: tenant_low_id/tenant_high_id)
        elif t["rls"] and "tenant" in t["parents"] and t["name"] != "tenant" and any("hocx_rls_" in e for e in _app_expressions(t)):
            covered[t["name"]] = "tenant_ref"
    # Untertabellen: so lange wiederholen, bis keine neue Ebene dazukommt
    changed = True
    while changed:
        changed = False
        for t in tables:
            if t["name"] in covered or t["has_tenant_id"] or not t["rls"]:
                continue
            for parent in t["parents"]:
                if parent == t["name"] or parent not in covered:
                    continue
                if any(_reads(e, parent) for e in _app_expressions(t)):
                    covered[t["name"]] = f"child:{parent}"
                    changed = True
                    break
    gaps: dict[str, str] = {}
    for name, t in by_name.items():
        if name in covered:
            continue
        reason = (global_list.get(name) or "").strip()
        if reason:
            covered[name] = "global"
            continue
        if t["has_tenant_id"]:
            gaps[name] = "tenant_id ohne RLS-Policy über den Mandantenkontext"
        elif t["rls"]:
            gaps[name] = "RLS ohne nachweisbare Policy über eine geschützte Elterntabelle"
        else:
            gaps[name] = "ohne RLS und nicht in rls_global_tables.json"
    return covered, gaps


def test_every_table_is_tenant_scoped_child_scoped_or_listed_as_global(db):
    covered, gaps = classify(load_catalog(db), load_global_list())
    assert gaps == {}, "Tabellen ohne RLS-Nachweis (Policy ergänzen oder begründet in rls_global_tables.json): " + json.dumps(gaps, indent=1, ensure_ascii=False)
    assert sum(1 for kind in covered.values() if kind == "tenant_id") > 100
    assert sum(1 for kind in covered.values() if kind.startswith("child:")) > 30


def test_global_list_has_no_stale_or_unjustified_entries(db):
    names = {t["name"] for t in load_catalog(db)}
    listed = load_global_list()
    assert sorted(set(listed) - names) == [], "Einträge ohne Tabelle aus rls_global_tables.json entfernen"
    assert [name for name, reason in listed.items() if len((reason or "").strip()) < 10] == []


def test_global_list_does_not_hide_protected_tables(db):
    """Steht eine Tabelle in der Liste, obwohl sie Mandantendaten über tenant_id trägt, muss sie
    ausdrücklich begründet sein - heute nur Plattform-Protokolle und öffentliche DNS-Daten."""
    with_tenant = {t["name"] for t in load_catalog(db) if t["has_tenant_id"]}
    assert sorted(with_tenant & set(load_global_list())) == ["overload_rejection", "system_error_log", "tenant_domain"]


@pytest.mark.owner_setup(reason="legt Probe-Tabellen an (CREATE in public nur für die Eigentümerrolle)")
def test_a_new_table_without_policy_is_reported(db):
    """Akzeptanzkriterium A-06: neue Tabelle (auch Untertabelle ohne tenant_id) ohne RLS und ohne
    Listeneintrag lässt das Inventar fehlschlagen; eine Policy ohne Bezug zur Elterntabelle reicht nicht."""
    with db.begin_nested() as savepoint:
        db.execute(text("CREATE TABLE public.zz_rls_probe_child (id bigserial PRIMARY KEY, protocol_id bigint REFERENCES protocol(id))"))
        db.execute(text("CREATE TABLE public.zz_rls_probe_open (id bigserial PRIMARY KEY, tenant_id bigint)"))
        db.execute(text("CREATE TABLE public.zz_rls_probe_fake (id bigserial PRIMARY KEY, protocol_id bigint REFERENCES protocol(id))"))
        db.execute(text("ALTER TABLE public.zz_rls_probe_fake ENABLE ROW LEVEL SECURITY"))
        db.execute(text("CREATE POLICY p ON public.zz_rls_probe_fake USING (true)"))
        db.execute(text("CREATE TABLE public.zz_rls_probe_ok (id bigserial PRIMARY KEY, protocol_id bigint REFERENCES protocol(id))"))
        db.execute(text("ALTER TABLE public.zz_rls_probe_ok ENABLE ROW LEVEL SECURITY"))
        db.execute(text(
            "CREATE POLICY p ON public.zz_rls_probe_ok TO hocx_app USING ((SELECT public.hocx_rls_tenant()) IS NULL"
            " OR EXISTS (SELECT 1 FROM protocol p WHERE p.id = protocol_id))"
        ))
        _covered, gaps = classify(load_catalog(db), load_global_list())
        savepoint.rollback()
    assert set(gaps) == {"zz_rls_probe_child", "zz_rls_probe_open", "zz_rls_probe_fake"}
