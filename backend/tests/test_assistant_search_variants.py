"""Suche des Assistenten mit Wortstamm und Synonymen (hocX 1.19, QW8).

- ``protocol_search``, ``file_text_search`` und ``lists_search`` erweitern jedes Wort, das das Modell selbst
  geschrieben hat, um seinen Wortstamm und um Synonyme (Grundstock der App-Suche und eigene Liste der
  Organisation): «Sponsoren» findet die Liste «Sponsoring», «Mietvertrag» den «Pachtvertrag».
- Aufgelöste Platzhalter (Namen) werden nie erweitert; ein Name im Suchtext trifft im Assistenten weiterhin nie.
- Läuft unter den echten Werkzeug-Rollen (Grant 2130 auf ``search_synonym_group``).
"""
from __future__ import annotations

from sqlalchemy import text

from app.claude_access.search_text import stem, variant_groups
from app.models.entities import SearchSynonymGroup
from tests.factories import make_list_definition, make_protocol_element, make_protocol_element_block, make_protocol_text
from tests.test_claude_access import _call, _connection, _payload, club, connector_settings, jpeg  # noqa: F401 - Fixtures
from tests.test_claude_access_areas import _document, areas  # noqa: F401 - Fixture
from tests.test_claude_access_tool_context import _run
from tests.test_claude_access_tools_w117 import _assistant


def test_stem_cuts_common_endings_but_keeps_short_words():
    assert stem("Sponsoren") == "sponsor" and stem("Sponsoring") == "sponsor"
    assert stem("Beiträge") == "beitrag"
    assert stem("Lager") is None and stem("Zelt") is None and stem("2026") is None


def test_variants_only_for_words_the_model_wrote(db, club):  # noqa: F811
    principal = _assistant(db, club["anna"])
    table = variant_groups(db, principal, ["Mietvertrag", "Muster"], "Mietvertrag", "protocols")
    assert "pachtvertrag" in table["Mietvertrag"]
    # «Muster» stammt aus einem aufgelösten Platzhalter (nicht im sichtbaren Suchtext): nie erweitert
    assert table["Muster"] == ["Muster"]


def test_lists_search_finds_sponsoring_for_sponsoren(db, club):  # noqa: F811
    definition = make_list_definition(db, club["tenant"].id, name="Sponsoring 2027", first_title="Firma")
    found = _payload(_run(db, _assistant(db, club["anna"]), "lists_search", {"query": "Sponsoren"}))["listen"]
    assert [item["id"] for item in found] == [str(definition.public_id)]
    # Kein Listenname passt: seit 1.19 alle Listen mit Hinweis statt leer (das Modell suchte oft nach dem Inhalt)
    other = _payload(_run(db, _assistant(db, club["anna"]), "lists_search", {"query": "Zelte"}))
    assert "hinweis" in other and str(definition.public_id) in [item["id"] for item in other["listen"]]


def test_protocol_search_uses_builtin_and_tenant_synonyms(db, club):  # noqa: F811
    element = make_protocol_element(db, club["final"].id, sort_index=9, section_name="Heim")
    block = make_protocol_element_block(db, element.id, {}, element_type_code="text")
    make_protocol_text(db, block.id, "Der Pachtvertrag für das Heim läuft bis 2030.")
    db.add(SearchSynonymGroup(tenant_id=club["tenant"].id, terms=["chalet", "heim"], words=["Chalet", "Heim"], position=0))
    db.flush()
    principal = _assistant(db, club["anna"])
    hits = _payload(_run(db, principal, "protocol_search", {"query": "Mietvertrag"}))["treffer"]
    assert hits and "Pachtvertrag" in hits[0]["auszug"]
    # Eigene Synonyme der Organisation (Einstellungen › Suche)
    assert _payload(_run(db, principal, "protocol_search", {"query": "Chalet Pachtvertrag"}))["treffer"]
    # Connector-Rolle liest die eigene Liste ebenso
    _row, token, _ = _connection(db, club["anna"], {"protocols": {"mask_names": False}})
    assert _payload(_call(db, token, "protocol_search", {"query": "Mietvertrag"}))["treffer"]


def test_file_text_search_with_stem(db, areas):  # noqa: F811
    document = _document(db, areas["document"].tenant_id, "inserate.pdf", "Bitte das Inserat bis Ende Januar abgeben.")
    principal = _assistant(db, areas["anna"])
    hits = _payload(_run(db, principal, "file_text_search", {"query": "Inserate abgeben"}))["treffer"]
    assert [hit["datei"]["id"] for hit in hits] == [str(document.public_id)]


def test_names_never_match_even_with_variants(db, areas):  # noqa: F811
    principal = _assistant(db, areas["anna"])
    # Namen im Suchtext treffen im Assistenten nie (resolve_query), auch nicht über Wortstamm/Synonyme
    for query in ("Muster", "Anna Muster"):
        assert _payload(_run(db, principal, "file_text_search", {"query": query}))["treffer"] == []


def test_tool_roles_read_tenant_synonyms(db):
    check = "SELECT has_column_privilege(:role, 'public.search_synonym_group', :column, 'SELECT')"
    for role in ("hocx_assistant", "hocx_connector"):
        assert db.execute(text(check), {"role": role, "column": "terms"}).scalar() is True, role
        # Nur die Spalten, die die Suche braucht - nicht die Anzeigeform
        assert db.execute(text(check), {"role": role, "column": "words"}).scalar() is False, role


def test_variants_never_build_a_known_name(db, club):  # noqa: F811
    """Review: «Mustern» ist kein bekannter Name, sein Stamm «muster» aber Teil von «Anna Muster» - die Variante
    fällt mit Namensmaskierung weg (kein Orakel über Stamm oder Synonym)."""
    principal = _assistant(db, club["anna"])
    options = variant_groups(db, principal, ["Mustern"], "Mustern", "protocols")["Mustern"]
    assert options[0] == "Mustern" and not any("muster" in option.casefold() for option in options[1:])
    assert _payload(_run(db, principal, "protocol_search", {"query": "Mustern"}))["treffer"] == []
