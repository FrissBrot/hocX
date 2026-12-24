"""Claude-Zugriff 1.16, Paket W: hocx_whoami (W8), todo_stats (W1), Termin-Filter (W6) und Quellen (W9).

Geprüft mit Datenbank: Gründe je Bereich (nicht in der Verbindung, von der Organisation gesperrt,
Recht fehlt, nichts ausgewählt), dieselben Sichtbarkeitsregeln für Zahlen wie für todos_list
(Entwürfe, fremder Mandant, «vertraulich» nie gezählt), Maskierung (kein freier Tag-/Titelfilter,
maskierte Quellentitel), relative Pfade ohne Domain."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select, text

from app.core.swiss_date import swiss_today
from app.models import EventCategory
from tests.test_claude_access import _call, _connection, _payload, club, connector_settings, jpeg  # noqa: F401 - Fixtures
from tests.test_claude_access_areas import areas  # noqa: F401 - Fixture (Schritt 2)

CONFIDENTIAL = 2


def _remove_reader_permission(db, tenant_id: int, permission: str) -> None:
    db.execute(text("DELETE FROM tenant_role_permission WHERE permission_key = :p AND role_id IN "
                    "(SELECT id FROM tenant_role WHERE tenant_id = :t AND system_key = 'reader')"), {"p": permission, "t": tenant_id})
    db.flush()


# ── W8 hocx_whoami ─────────────────────────────────────────────────────────


def test_whoami_explains_each_area_with_reason(db, areas):
    db.execute(text("UPDATE claude_access_tenant SET area_files = false WHERE tenant_id = :t"), {"t": areas["tenant"].id})
    db.flush()
    _row, access, _ = _connection(db, areas["anna"], {"protocols": {}, "files": {}, "todos": {}}, legacy=False)
    result = _call(db, access, "hocx_whoami")
    assert not result.is_error, result.text
    data = _payload(result)
    by_area = {entry["bereich"]: entry for entry in data["bereiche"]}
    assert set(by_area) == {"protocols", "photos", "todos", "events", "files", "submissions"}
    assert by_area["events"]["grund"] == "area_not_in_connection" and not by_area["events"]["erlaubt"] and by_area["events"]["text"]
    assert by_area["files"]["grund"] == "area_capped"
    # Bereich gewählt, aber ohne Auswahl (1.11: leer = nichts)
    assert by_area["todos"]["grund"] == "nothing_released" and by_area["protocols"]["grund"] == "nothing_released"
    assert data["klassifizierung"]["hoechste_stufe"] == "internal"
    assert set(data["rechte"]) <= {"meetings.read", "photos.read", "files.read", "submissions.read", "todos.read_all"}
    assert {entry["bereich"] for entry in data["nie_ueber_verbindung"]} >= {"finances", "fines", "participants"}
    # Keine Namen von Personen (auch nicht der eigenen)
    for name in ("Anna", "Muster", "Vera", "Vorstand", "Leo"):
        assert name not in result.text


def test_whoami_names_missing_permission_and_masking(db, areas):
    _remove_reader_permission(db, areas["tenant"].id, "meetings.read")
    _row, access, _ = _connection(db, areas["reader"], {"todos": {"only_open": False}, "photos": {}})
    data = _payload(_call(db, access, "hocx_whoami"))
    todos = next(entry for entry in data["bereiche"] if entry["bereich"] == "todos")
    assert todos == {**todos, "erlaubt": False, "grund": "permission_missing", "recht": "meetings.read"}
    assert "meetings.read" in todos["text"]
    # Das Werkzeug selbst lehnt mit demselben Grund ab
    assert _call(db, access, "todo_stats").reason == "permission_missing"
    _r2, admin, _ = _connection(db, areas["admin"], {"todos": {"only_open": False}, "events": {"mask_names": False}})
    data = _payload(_call(db, admin, "hocx_whoami"))
    assert data["namen_maskiert"] == {"todos": True, "events": False}
    assert data["pendenzen_ohne_protokoll"] in ("alle", "eigene")


# ── W1 todo_stats ──────────────────────────────────────────────────────────


def _list_ids(db, access, **args) -> set[str]:
    items = _payload(_call(db, access, "todos_list", {"limit": 50, **args}))["pendenzen"]
    return {item["id"] for item in items}


def test_todo_stats_counts_exactly_what_todos_list_shows(db, areas):
    today = swiss_today()
    areas["todo_free"].due_date = today - timedelta(days=1)
    areas["todo_final"].due_date = today + timedelta(days=3)
    db.flush()
    _row, access, _ = _connection(db, areas["anna"], {"todos": {"only_open": False}})
    result = _call(db, access, "todo_stats", {"per_day_days": 10})
    assert not result.is_error, result.text
    numbers = _payload(result)["zahlen"]
    listed = _list_ids(db, access)
    assert numbers["gesamt"] == len(listed) == 3  # ohne Entwurf, ohne fremden Mandanten
    assert numbers["offen"] == 2 and numbers["erledigt"] == 1
    assert numbers["ueberfaellig"] == 1 and numbers["faellig_7_tage"] == 1 and numbers["faellig_30_tage"] == 1
    assert numbers["je_tag"] == [{"datum": (today + timedelta(days=3)).isoformat(), "offen": 1}]
    assert "ENTWURF" not in result.text and "Kasse" not in result.text and "busse" not in result.text.lower()
    # Keine Objekte in der Ausgabe
    assert str(areas["todo_final"].public_id) not in result.text


def test_todo_stats_never_counts_confidential_or_foreign(db, areas):
    _row, access, _ = _connection(db, areas["anna"], {"todos": {"only_open": False}})
    before = _payload(_call(db, access, "todo_stats"))["zahlen"]["gesamt"]
    # Pendenz aus einem vertraulichen Protokoll: weder gelistet noch gezählt
    areas["final"].classification = CONFIDENTIAL
    db.flush()
    after = _payload(_call(db, access, "todo_stats"))["zahlen"]["gesamt"]
    assert after == before - 1 == len(_list_ids(db, access))
    assert str(areas["todo_final"].public_id) not in _list_ids(db, access)
    # Fremder Mandant: zählt nur, was er selbst in todos_list sieht (nie die Pendenzen dieses Vereins)
    _r2, foreign, _ = _connection(db, areas["stranger"], {"todos": {"only_open": False}})
    assert _payload(_call(db, foreign, "todo_stats"))["zahlen"]["gesamt"] == len(_list_ids(db, foreign)) <= 1


def test_todo_stats_follows_connection_filters_and_masking(db, areas):
    # Verbindung nur offene: erledigte zählen nie
    _r1, only_open, _ = _connection(db, areas["anna"], {"todos": {}})
    data = _payload(_call(db, only_open, "todo_stats"))
    assert data["zahlen"]["erledigt"] == 0 and data["nur_offene_freigegeben"] is True
    # Maskierung: freier Tag-Filter wird ignoriert (Hinweis), ohne Maskierung filtert er
    _r2, masked, _ = _connection(db, areas["anna"], {"todos": {"only_open": False}})
    data = _payload(_call(db, masked, "todo_stats", {"tag": "Lager"}))
    assert "hinweis" in data and data["zahlen"]["gesamt"] == 3
    _r3, plain, _ = _connection(db, areas["admin"], {"todos": {"only_open": False, "mask_names": False}})
    data = _payload(_call(db, plain, "todo_stats", {"tag": "Lager"}))
    assert "hinweis" not in data and data["zahlen"]["gesamt"] == 1
    # Ohne Bereich in der Verbindung: abgelehnt
    _r4, without, _ = _connection(db, areas["anna"], {"protocols": {}})
    assert _call(db, without, "todo_stats").reason == "area_not_in_connection"
    assert _call(db, without, "todo_stats", {"per_day_days": 61}).is_error


# ── W6 Termin-Filter ───────────────────────────────────────────────────────


def test_events_filters_query_category_cancelled(db, areas):
    _row, plain, _ = _connection(db, areas["admin"], {"events": {"mask_names": False}})
    titles = lambda result: [item["titel"] for item in _payload(result)["termine"]]  # noqa: E731
    assert titles(_call(db, plain, "events_list", {"date_from": "2020-01-01", "query": "sommer"})) == ["Sommerlager mit Anna Muster"]
    areas["camp"].is_cancelled = True
    holiday = db.scalar(select(EventCategory).where(EventCategory.code == "holiday"))
    areas["old_event"].event_category_id = holiday.id
    db.flush()
    remaining = titles(_call(db, plain, "events_list", {"date_from": "2020-01-01", "exclude_cancelled": True}))
    assert "Sommerlager mit Anna Muster" not in remaining and "Altes Treffen" in remaining
    assert titles(_call(db, plain, "events_list", {"date_from": "2020-01-01", "category": "holiday"})) == ["Altes Treffen"]
    assert "FREMDER-TERMIN" not in _call(db, plain, "events_list", {"date_from": "2020-01-01", "query": "termin"}).text
    assert _call(db, plain, "events_list", {"category": "x y"}).reason == "invalid_arguments"


def test_events_query_with_masking_rejects_names_and_allows_topics(db, areas):
    _row, masked, _ = _connection(db, areas["anna"], {"events": {}})
    # 1.19 (QW2): Titelsuche über resolve_query wie todos_list - ein Name im Suchtext wird abgelehnt (kein Orakel)
    assert _call(db, masked, "events_list", {"date_from": "2020-01-01", "query": "Anna"}).reason == "query_names"
    data = _payload(_call(db, masked, "events_list", {"date_from": "2020-01-01", "query": "Sommerlager"}))
    assert len(data["termine"]) == 1
    assert all("Anna" not in (item["titel"] or "") for item in data["termine"])


# ── W9 Quellen ─────────────────────────────────────────────────────────────


def test_sources_are_relative_paths_and_masked(db, areas):
    _row, access, _ = _connection(db, areas["anna"], {"todos": {"only_open": False}, "events": {}, "protocols": {}})
    todos = _payload(_call(db, access, "todos_list", {"limit": 50}))["pendenzen"]
    zelt = next(item for item in todos if "Zelt" in item["aufgabe"])
    assert zelt["quelle"] == {"titel": zelt["aufgabe"], "datum": "2026-03-01", "pfad": f"/todos?todo={zelt['id']}"}
    assert "Anna" not in zelt["quelle"]["titel"]
    events = _payload(_call(db, access, "events_list", {"date_from": "2020-01-01"}))["termine"]
    camp = next(item for item in events if item["ort"] == "Zeltplatz")
    # 1.19: der Pfad öffnet den Termin (``/events?event=``)
    assert camp["quelle"] == {"titel": camp["titel"], "datum": "2026-07-10", "pfad": f"/events?event={camp['id']}"} and "Anna" not in camp["titel"]
    protocols = _payload(_call(db, access, "protocols_list"))["protokolle"]
    first = protocols[0]
    assert first["quelle"]["pfad"] == f"/protocols/{first['id']}" and first["quelle"]["datum"] == first["datum"]
    detail = _payload(_call(db, access, "protocol_get", {"protocol_id": first["id"]}))
    assert detail["quelle"]["pfad"] == f"/protocols/{first['id']}"
    for item in todos + events + protocols + [detail]:
        assert item["quelle"]["pfad"].startswith("/") and "://" not in item["quelle"]["pfad"]
