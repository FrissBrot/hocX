"""Verbindungsparameter der App-Verbindungen (app/core/db.py, APP_CONNECTION_OPTIONS)."""
from sqlalchemy import text

from app.core.db import APP_CONNECTION_OPTIONS, engine


def test_app_connection_runs_without_jit():
    """JIT ist für jede Verbindung der App aus (1.17, TTFB): Backend, Worker, Connector und Assistent
    nutzen denselben Engine - auch nach einem Rollback bleibt es aus (Startwert der Verbindung)."""
    assert "-c jit=off" in APP_CONNECTION_OPTIONS
    with engine.connect() as connection:
        assert connection.scalar(text("SHOW jit")) == "off"
        assert connection.scalar(text("SHOW plan_cache_mode")) == "force_custom_plan"
        connection.rollback()
        connection.execute(text("RESET ALL"))
        assert connection.scalar(text("SHOW jit")) == "off"
