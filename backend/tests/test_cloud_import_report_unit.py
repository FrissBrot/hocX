"""Datei-Import: abgeleitete Anzeige-Angaben (services/cloud_import/report.py) - ohne Datenbank.

Gerade gelesener Ordner beim Auflisten und Bilderzahl je Album im Bericht.
"""

from app.services.cloud_import import report


def test_current_path_is_the_head_of_the_queue_only_while_listing():
    state = {"initialized": True, "queue": [{"ref": "r1", "path": "Fotos/2024"}, {"ref": "r2", "path": "Dokumente"}], "folders": 3}
    assert report.current_listing_path("listing", state) == "Fotos/2024"
    # Vor dem Auflisten, nach dem Auflisten und im Lauf: nichts ausliefern
    for status in ("draft", "ready", "queued", "running", "needs_reauth", "done", "failed", "cancelled"):
        assert report.current_listing_path(status, state) is None


def test_current_path_handles_missing_and_malformed_state():
    assert report.current_listing_path("listing", None) is None
    assert report.current_listing_path("listing", {}) is None
    assert report.current_listing_path("listing", {"queue": []}) is None
    assert report.current_listing_path("listing", {"queue": "Fotos"}) is None
    assert report.current_listing_path("listing", {"queue": ["Fotos"]}) is None
    assert report.current_listing_path("listing", {"queue": [{"ref": "r1"}]}) is None
    assert report.current_listing_path("listing", {"queue": [{"ref": "r1", "path": "   "}]}) is None
    assert report.current_listing_path("listing", {"queue": [{"ref": "r1", "path": 7}]}) is None
    # Google-Auswahl legt nur die Sitzung ab, keine Warteschlange
    assert report.current_listing_path("listing", {"picker_session": "abc"}) is None


def test_current_path_never_exposes_the_provider_reference():
    state = {"queue": [{"ref": "geheime-anbieter-id", "path": "Vorstand"}], "cursor": "seiten-cursor"}
    assert report.current_listing_path("listing", state) == "Vorstand"


def test_long_paths_keep_the_folder_being_read():
    deep = "/".join(f"Ordner-{i:03d}" for i in range(80)) + "/Sommerlager 2025"
    shown = report.current_listing_path("listing", {"queue": [{"ref": "r", "path": deep}]})
    assert shown is not None and len(shown) <= report.MAX_CURRENT_PATH_LENGTH
    assert shown.startswith("…/") and shown.endswith("/Sommerlager 2025")
    # an einer Ordnergrenze gekürzt, kein angeschnittener Name
    assert shown[2:].split("/")[0].startswith("Ordner-")
    # ein einzelner überlanger Name wird trotzdem begrenzt
    single = report.current_listing_path("listing", {"queue": [{"ref": "r", "path": "x" * 900}]})
    assert single is not None and len(single) <= report.MAX_CURRENT_PATH_LENGTH


def test_album_images_are_summed_per_named_album():
    start = {"Lager": {"reused": False, "candidates": 0}}
    first = report.with_album_images(start, "Lager", 3)
    assert first == {"Lager": {"reused": False, "candidates": 0, "images": 3}}
    # neues Dict (JSONB-Änderung), Ausgang unverändert
    assert first is not start and start == {"Lager": {"reused": False, "candidates": 0}}
    second = report.with_album_images(first, "Lager", 2)
    assert second["Lager"]["images"] == 5 and second["Lager"]["reused"] is False


def test_album_images_ignore_unknown_albums_and_non_positive_counts():
    start = {"Lager": {"reused": True, "candidates": 2}}
    # per ID gewähltes Album hat keinen Berichtseintrag: es entsteht auch keiner
    assert report.with_album_images(start, "Fremd", 4) == start
    assert report.with_album_images(start, "Lager", 0) == start
    assert report.with_album_images(start, "Lager", -1) == start
    assert report.with_album_images(None, "Lager", 2) == {}
    assert report.with_album_images({"Lager": "kaputt"}, "Lager", 2) == {"Lager": "kaputt"}


def test_album_rows_are_sorted_and_tolerate_old_reports():
    rows = report.album_rows(
        {
            "Sommerlager": {"reused": True, "candidates": 2, "images": 304},
            "Abendhock": {"reused": False, "candidates": 0},  # Auftrag vor 1.7: nicht gezählt
            "Kaputt": None,
            "Schräg": {"reused": 1, "candidates": "viele", "images": True},
        }
    )
    assert [row["name"] for row in rows] == ["Abendhock", "Kaputt", "Schräg", "Sommerlager"]
    assert rows[0] == {"name": "Abendhock", "reused": False, "candidates": 0, "images": None}
    assert rows[1] == {"name": "Kaputt", "reused": False, "candidates": 0, "images": None}
    assert rows[2] == {"name": "Schräg", "reused": True, "candidates": 0, "images": 0}
    assert rows[3] == {"name": "Sommerlager", "reused": True, "candidates": 2, "images": 304}
    assert report.album_rows(None) == [] and report.album_rows({}) == []
