"""Claude-Connector: Obergrenze «intern» (1.15, K4) Ende zu Ende über die Werkzeuge.

Vertrauliche Protokolle und Fotos erscheinen in keiner Liste und sind einzeln wie unbekannte IDs
(gleiche Antwort, kein Orakel). Dass auch eine Rolle bis «vertraulich» über Claude nur «intern»
sieht, prüft ``test_classification_hard_limits.test_cut_user_caps_the_level_at_internal``.
"""
from __future__ import annotations

import uuid

from tests.test_claude_access import _call, _connection, _payload, club, connector_settings, jpeg  # noqa: F401 - Fixtures

CONFIDENTIAL = 2


def test_confidential_protocol_never_reaches_claude(db, club):
    final_id, final_b_id = club["final"].public_id, club["final_b"].public_id
    club["final"].classification = CONFIDENTIAL
    db.flush()
    _row, access, _ = _connection(db, club["anna"], {"protocols": {}})

    listed = _call(db, access, "protocols_list")
    assert not listed.is_error
    assert str(final_id) not in listed.text and "V-1/2026" not in listed.text
    assert str(final_b_id) in listed.text
    unknown = _call(db, access, "protocol_get", {"protocol_id": str(uuid.uuid4())})
    secret = _call(db, access, "protocol_get", {"protocol_id": str(final_id)})
    assert secret.is_error and secret.text == unknown.text


def test_confidential_photo_never_reaches_claude(db, club, jpeg):
    photo_id = club["in_album"].public_id
    club["in_album"].classification = CONFIDENTIAL
    db.flush()
    _row, access, _ = _connection(db, club["anna"], {"photos": {}})

    found = _payload(_call(db, access, "photos_search"))
    assert str(photo_id) not in str(found)
    unknown = _call(db, access, "photo_get_image", {"photo_id": str(uuid.uuid4())})
    secret = _call(db, access, "photo_get_image", {"photo_id": str(photo_id)})
    assert secret.is_error and secret.text == unknown.text
