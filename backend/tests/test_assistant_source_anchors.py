"""Fundstellen der Quellen-Chips (1.19, «Quellen markieren»): Ausschnitt aus dem Rohtext der Quelle, lokal
gewählt, nie pseudonymisiert, nie an den Anbieter; PDF-Pfad nur nach der Regel des Dateien-Tabs."""
from __future__ import annotations

import json
import re

from app.assistant import service
from app.assistant.source_anchors import QUOTE_MAX, choose, page_of
from app.claude_access import source_anchor
from app.claude_access.assistant_context import AssistantPrincipal
from tests.test_assistant_a2 import (  # noqa: F401 - Fixtures
    ROUTER_DATA, _final, _ready, _sent, _tool_text, _user, fake_provider, tool_phase_in_test_session,
)
from tests.test_claude_access import club, connector_settings  # noqa: F401 - Fixtures
from tests.test_claude_access_areas import areas  # noqa: F401 - Fixture


class _Channel:
    def __init__(self, channel: str) -> None:
        self.channel = channel


# ── Auswahl (rein) ────────────────────────────────────────────────────────────


def _anchor(*texts: str, kind: str = "protocol", focus=()) -> dict:
    return source_anchor.attach({"pfad": "/x"}, _Channel("assistant"),
                                [source_anchor.candidate(text, block=f"b{index}", element="e1") for index, text in enumerate(texts)],
                                focus=list(focus), kind=kind)[source_anchor.ANCHOR_KEY]


def test_quote_is_verbatim_sentence_with_best_overlap():
    anchor = _anchor("Begrüssung durch die Leitung. Kurzer Rückblick.",
                     "Das **Sommerlager** 2027 findet in Hasliberg statt. Die Anmeldung läuft bis Ende März.")
    mark = choose(anchor, "Laut Protokoll findet das Sommerlager 2027 in Hasliberg statt.")
    assert mark == {"block": "b1", "element": "e1", "quote": "Das Sommerlager 2027 findet in Hasliberg statt."}
    # Markdown ist entfernt, der Ausschnitt steht wörtlich im (bereinigten) Rohtext
    assert mark["quote"] in anchor["candidates"][1]["text"]


def test_long_sentence_trimmed_around_match_and_focus_word():
    long = "Einleitung " * 30 + "Nachtruhe ist um 22 Uhr, ausser am Abschlussabend. " + "Weiteres " * 30
    mark = choose(_anchor(long, kind="file", focus=["Nachtruhe"]), "Um 22 Uhr ist Nachtruhe.")
    assert "Nachtruhe ist um 22 Uhr" in mark["quote"] and len(mark["quote"]) <= QUOTE_MAX
    assert mark["quote"] in long


def test_no_overlap_gives_block_without_quote_or_nothing():
    single = _anchor("Ganz anderer Inhalt hier.")
    assert choose(single, "Nichts davon passt.") == {"block": "b0", "element": "e1"}
    assert choose(_anchor("Eins hier.", "Zwei dort."), "Nichts davon passt.") is None
    assert choose(None, "x") is None and choose({"candidates": "x"}, "x") is None


def test_placeholders_never_become_a_quote():
    """Steht in einem Text wörtlich ein Platzhalter (oder ein internes Token), gibt es keinen Ausschnitt."""
    anchor = _anchor("[Person 3] bestellt das Zelt für das Sommerlager.")
    mark = choose(anchor, "[Person 3] bestellt das Zelt für das Sommerlager.")
    assert mark is not None and "quote" not in mark
    token = _anchor("abcdP1 bestellt das Zelt für das Sommerlager.")
    assert "quote" not in (choose(token, "bestellt das Zelt für das Sommerlager") or {})


def test_page_from_extraction_blocks():
    content = {"blocks": [{"type": "paragraph", "text": "Erste Seite.", "page": 1},
                          {"type": "list", "items": [{"text": "Schlafsack mitnehmen", "level": 0}], "page": 3}]}
    assert page_of(content, "Schlafsack  mitnehmen") == 3
    assert page_of(content, "fehlt") is None and page_of({"blocks": [{"type": "paragraph", "text": "x"}]}, "x") is None


# ── Anker verlässt hocX nie ──────────────────────────────────────────────────


def test_anchor_only_in_assistant_channel_and_stripped_for_output():
    ref = {"titel": "T", "pfad": "/todos"}
    assert source_anchor.attach(ref, _Channel("connector"), [source_anchor.candidate("Anna Muster")], kind="todo") == ref
    with_anchor = source_anchor.attach(ref, _Channel("assistant"), [source_anchor.candidate("Anna Muster")], kind="todo")
    nested = {"treffer": [{"quelle": with_anchor}], "liste": {"quelle": with_anchor}}
    assert "Anna Muster" not in json.dumps(source_anchor.strip(nested))


def test_annotate_output_keeps_anchor_local(areas):  # noqa: F811
    principal = AssistantPrincipal(user=None, areas=frozenset())  # type: ignore[arg-type]
    ref = source_anchor.attach({"titel": "T", "pfad": "/todos?todo=1"}, principal, [source_anchor.candidate("Anna Muster")],
                               kind="todo")
    annotated = principal.annotate_output({"quelle": ref})
    assert source_anchor.ANCHOR_KEY not in annotated["quelle"] and annotated["quelle"]["kennung"] == "q1"
    assert principal.sources["q1"]["anchor"]["candidates"][0]["text"] == "Anna Muster"


# ── Ende zu Ende mit dem Fake-Anbieter ────────────────────────────────────────


def test_todo_source_carries_raw_quote_never_sent(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)

    def answer(request):
        listed = _tool_text(request, 0)
        assert "Anna Muster" not in listed and "anker" not in listed
        person = re.search(r"\[Person \d+\]", listed).group(0)
        return _final(f"{person} bestellt das Zelt.")

    fake_provider.replies = {"einordnung": [json.dumps({**ROUTER_DATA, "group": "todos"})]}
    fake_provider.tool_replies = [[("todos_list", {})], answer]
    result = service.ask(db, _user(db, anna), question="Wer bestellt das Zelt?", area="todos", locale="de")
    assert result.kind == "data_answer", result
    chip = next(chip for chip in result.data_sources if chip["path"] == f"/todos?todo={areas['todo_final'].public_id}")
    # Klartext aus der Datenbank, nicht die Rückersetzung (die setzte den ganzen Namen ein)
    assert chip["anchor"] == {"field": "task", "quote": "Anna Muster bestellt das Zelt"}
    assert "Anna Muster" not in _sent(fake_provider)


def test_file_source_opens_pdf_with_quote(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    fake_provider.replies = {"einordnung": [json.dumps({**ROUTER_DATA, "group": "files"})]}
    fake_provider.tool_replies = [[("file_text_search", {"query": "Lager"})], _final("Der Bericht beschreibt das Lager.")]
    result = service.ask(db, _user(db, anna), question="Was steht im Bericht zum Lager?", area="files", locale="de")
    assert result.kind == "data_answer", result
    document = areas["document"]
    chip = next(chip for chip in result.data_sources if chip["path"] == f"/files?open={document.public_id}")
    assert chip["anchor"]["quote"] == "Bericht von Anna Muster über das Lager."
    # PDF-Original: relativer API-Pfad der Ablage, nie eine Domain
    assert chip["pdf"].startswith("/api/documents/") and chip["pdf"].endswith("/files/original")
    assert "Anna Muster" not in _sent(fake_provider)


# ── Security-Review 1.19 ─────────────────────────────────────────────────────


def test_sentence_split_is_linear_and_keeps_lines_without_punctuation():
    import time

    text = "wort " * 800 + "\nfoo"
    started = time.monotonic()
    for _ in range(80):
        choose({"kind": "protocol", "candidates": [{"text": text, "block": "b"}]}, "nichts passt")
    assert time.monotonic() - started < 1.0
    # Überschrift/Listenpunkt ohne Satzzeichen wird ein Ausschnitt
    mark = choose(_anchor("Traktanden\nSchlafsack mitnehmen\nEnde"), "Bitte den Schlafsack mitnehmen.")
    assert mark["quote"] == "Schlafsack mitnehmen"


def test_history_stores_no_quote():
    from app.assistant.history import stored_payload

    payload = {"kind": "data_answer", "confidential_offer": {"token": "x"}, "data_sources": [
        {"id": "q1", "path": "/protocols/x", "anchor": {"block": "b", "quote": "Anna Muster bestellt"}},
        {"id": "q2", "path": "/todos", "anchor": {"quote": "nur Text"}},
        {"id": "q3", "path": "/events"},
    ]}
    stored = stored_payload(payload)
    assert "confidential_offer" not in stored and "Anna" not in json.dumps(stored) and "nur Text" not in json.dumps(stored)
    assert stored["data_sources"][0]["anchor"] == {"block": "b"} and "anchor" not in stored["data_sources"][1]


def test_file_target_only_own_tenant_and_no_images(db, areas):  # noqa: F811
    from app.assistant.source_anchors import _file_target

    user = _user(db, areas["anna"])
    own = _file_target(db, user, str(areas["document"].public_id), "Lager")
    assert own["pdf"].startswith("/api/documents/")
    # Datei eines fremden Mandanten: nichts (wie nicht vorhanden)
    assert _file_target(db, user, str(areas["foreign_document"].public_id), "FREMD") == {}
    assert _file_target(db, user, "kein-uuid", None) == {}
    areas["document"].mime_type = "image/png"
    db.flush()
    assert _file_target(db, user, str(areas["document"].public_id), None) == {}
