"""Mail «Claude-Zugriff»: Ablaufdatum in Schweizer Zeit, nicht als UTC-Tag."""
from datetime import UTC, datetime

from app.notifications.render import render_claude_connection


def test_ablaufdatum_in_schweizer_zeit():
    # 23:30 UTC im Winter = 00:30 Uhr am 2. Januar in Zürich
    item = {"kind": "claude.connection_created", "name": "Test", "areas": [], "expires_at": datetime(2027, 1, 1, 23, 30, tzinfo=UTC)}
    rendered = render_claude_connection(
        lang="de", items=[item], recipient_name="Max", tenant_name="Org", base_url=None, can_login=False,
    )
    assert "02.01.2027" in rendered.text
    assert "01.01.2027" not in rendered.text
