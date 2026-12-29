import os

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

# Vor dem ersten Import aus `app`: unter pytest-xdist eigene Datenbank, Redis-DB, S3-Präfix und
# Arbeitsordner je Worker (tests/_xdist_isolation.py). Ohne xdist ohne Wirkung.
from tests._xdist_isolation import isolate_worker

isolate_worker()
# Messphase M15 (app/core/rls_unscoped_monitor.py): in der Suite aus - Setup und Prüfungen laufen
# bewusst ohne Mandantenkontext. tests/test_rls_unscoped_monitor.py schaltet ihn selbst ein.
os.environ.setdefault("RLS_UNSCOPED_MONITOR", "false")
# Parser-Dienst (app/parser/): die Suite dekodiert im eigenen Prozess; den echten Dienst mit
# Socket, Kindprozessen, Landlock und seccomp prüfen tests/test_parser_service.py.
os.environ.setdefault("PARSER_MODE", "inline")
# Tests erzeugen HEIC-Beispieldateien selbst; die App registriert pillow-heif nur noch im
# Parser-Dienst (app/parser/ops/images.py).
import pillow_heif  # noqa: E402

pillow_heif.register_heif_opener()

from app.core.db import engine  # noqa: E402 - erst nach isolate_worker()
# Tag der Modulkonstanten = Tag beim Sammeln (vor dem Import der Testmodule festgehalten)
from tests._swiss_day import refresh_if_day_changed  # noqa: E402


@pytest.fixture(autouse=True)
def _swiss_day_constants():
    """Lauf über Mitternacht Zürich: Tageskonstanten der Testmodule (``TODAY = swiss_today()``) folgen dem
    neuen Tag, wie der Dienst (tests/_swiss_day.py)."""
    refresh_if_day_changed()


@pytest.fixture(autouse=True)
def _forget_auth_events():
    """Sicherheitsereignisse (auth_event) schreibt app/auth_security/events.py in einer eigenen
    Transaktion - sie überleben das Zurückrollen der Testtransaktion. Nach jedem Test löschen,
    damit Alarmregeln und Zählungen anderer Tests nicht davon abhängen."""
    yield
    from sqlalchemy import text

    # hocx_app darf auth_event nicht löschen (Migration 0370, M18) - im RLS-Testmodus räumt die
    # Eigentümerrolle (DATABASE_URL) auf.
    with _owner_engine().begin() as connection:
        connection.execute(text("DELETE FROM auth_event"))


_OWNER_ENGINE = None


def _owner_engine():
    """Engine der Eigentümerrolle für Aufräumarbeiten ausserhalb der Testtransaktion. Ohne
    RLS-Testmodus ist das die Engine der App (sie läuft dann ohnehin als Eigentümerin)."""
    global _OWNER_ENGINE
    if os.environ.get("HOCX_TEST_RLS") != "1":
        return engine
    if _OWNER_ENGINE is None:
        from sqlalchemy import create_engine

        from app.core.config import settings

        # pool_pre_ping: Restore-Tests beenden alle Verbindungen (pg_terminate_backend)
        _OWNER_ENGINE = create_engine(settings.database_url, future=True, pool_size=1, max_overflow=0, pool_pre_ping=True)
    return _OWNER_ENGINE


def _flush_auth_counters() -> None:
    try:
        from app.core import rate_limit
        from app.core.redis_client import get_ratelimit_redis_sync, get_redis_sync

        for client in {id(c): c for c in (get_redis_sync(), get_ratelimit_redis_sync())}.values():
            for pattern in ("ratelimit:*", "authsec:*", "authblock:*"):
                keys = list(client.scan_iter(pattern, count=1000))
                if keys:
                    client.delete(*keys)
        rate_limit.local_window.clear()
    except Exception:  # noqa: BLE001 - ohne Redis (reine Unit-Tests) gibt es nichts zu leeren
        pass
    from sqlalchemy import text
    from sqlalchemy.exc import OperationalError, ProgrammingError

    try:
        # 1.19: Sperren liegen zusätzlich in der DB (blocks.py) - sonst lüde der Abgleich sie zurück
        with _owner_engine().begin() as connection:
            connection.execute(text("SELECT set_config('app.rls_system', 'tests:flush_auth', true)"))
            connection.execute(text("DELETE FROM auth_source_block"))
            connection.execute(text("DELETE FROM auth_block_history"))
    except (OperationalError, ProgrammingError):  # ohne DB bzw. vor der Migration gibt es nichts zu leeren
        pass


@pytest.fixture(autouse=True)
def _no_admin_action_alert_delivery(monkeypatch):
    """Admin-Alarm (app/auth_security/admin_action_alert.py) versendet in einem eigenen Thread bzw.
    im CLI synchron über eigene Sessions - in fremden Tests ginge das an SMTP/ntfy und schriebe
    Versandstatus und Fehlerprotokoll ausserhalb der Testtransaktion. Standardmässig aus;
    tests/test_admin_action_alert.py schaltet den Alarm gezielt ein."""
    from app.auth_security import admin_action_alert

    monkeypatch.setattr(admin_action_alert, "alert", lambda *args, **kwargs: False)


@pytest.fixture(autouse=True)
def _fresh_auth_counters():
    """Anmeldeschutz (app/auth_security/guard.py): Zähler je Quelle, Netz und Konto liegen in Redis
    und überdauern den Test. Testaufrufe kommen alle von derselben Quelle (meist ohne IP) - ohne
    Leeren griffe die Quellgrenze nach einigen Tests mit Logins (Konten wie Plattform-Admins) in
    fremden Tests. Vor jedem Test leeren."""
    _flush_auth_counters()
    yield


@pytest.fixture(autouse=True)
def _fresh_async_redis_pools():
    """Die asynchronen Redis-Pools (app/core/redis_client.py) hängen an der Event-Loop, in der ihre
    Verbindungen entstanden; jeder TestClient/asyncio.run hat eine eigene. Hatte ein früherer Test
    derselben Sitzung den Pool benutzt, scheiterten spätere Lifespans mit «attached to a different
    loop» bzw. beim Schliessen mit «Event loop is closed» - je nach Reihenfolge, die unter
    pytest-xdist und in CI-Shards eine andere ist als seriell. Wie ein frischer Prozess: jeder Test
    beginnt ohne Pool (die alten Verbindungen gehören zu längst beendeten Loops)."""
    from app.core import redis_client

    redis_client._pool = None
    redis_client._pubsub_pool = None
    yield


@pytest.fixture(scope="session", autouse=True)
def _midnight_window_active():
    """Mitternachts-Prüflauf (scripts/test-midnight.sh): Prozess (TZ) und DB-Sitzungen (PGTZ) laufen in einer
    Zone, deren Kalendertag gerade nicht der Schweizer ist - wie UTC zwischen 00:00 und 01:00/02:00 Zürich.
    Sonst bricht der Lauf ab, statt ein «grün» ohne Wirkung zu melden."""
    zone = os.environ.get("HOCX_TEST_MIDNIGHT_ZONE")
    if not zone:
        yield
        return
    from datetime import date

    from sqlalchemy import text

    from app.core.swiss_date import swiss_today

    with engine.connect() as connection:
        db_day, db_zone = connection.execute(text("SELECT current_date, current_setting('TimeZone')")).one()
    db_shifted = db_day != swiss_today() and db_zone == zone
    if os.environ.get("HOCX_TEST_MIDNIGHT_DB") == "0":  # Durchgang «nur Prozess» (Gleitzeiten, siehe Skript)
        db_shifted = db_zone != zone
    if not (date.today() != swiss_today() and db_shifted):  # noqa: DTZ011 - Prüfung des Fensters
        pytest.exit(f"Mitternachtsfenster nicht aktiv: lokal {date.today()}, DB {db_day} ({db_zone}), Zürich {swiss_today()}", 3)  # noqa: DTZ011
    yield


@pytest.fixture(scope="session", autouse=True)
def _document_studio_like_app_start():
    """Systemvorlagen und Standard-Brands wie beim App-Start (app/main.py::ensure_document_studio).

    Seriell erledigte das bisher nebenbei tests/test_app_lifespan_smoke.py, alphabetisch eine der
    ersten Dateien - Render-Tests (z. B. test_audit_2026_08_12_high_fixes_D.py) verliessen sich
    stillschweigend darauf. Unter pytest-xdist und in CI-Shards ist die Reihenfolge eine andere;
    deshalb einmal je Sitzung (je Worker-Datenbank) vorab, idempotent wie beim echten Start."""
    from sqlalchemy import select

    from app.documents import brand_service
    from app.documents.system_templates import sync_system_templates
    from app.models import Tenant

    # Als Eigentümerin wie der echte Start (im RLS-Testmodus läuft die App-Engine als hocx_app).
    with Session(bind=_owner_engine(), future=True) as session:
        sync_system_templates(session)
        for tenant in session.scalars(select(Tenant).order_by(Tenant.id.asc())):
            brand_service.ensure_default_brand(session, tenant.id)
        session.commit()
    yield


@pytest.fixture
def db():
    """A session bound to a connection wrapped in an outer transaction that's always
    rolled back at teardown. This runs against the same database the app itself uses
    (no separate test DB/container - see project decision to not stand up new test
    infra) but no test can ever leave a row behind: the code under test is free to call
    Session.commit() as usual, which only releases the inner SAVEPOINT (immediately
    reopened below), while the real COMMIT never happens until the outer transaction
    is rolled back here.
    """
    connection = engine.connect()
    outer_transaction = connection.begin()
    session = Session(bind=connection, autoflush=False, future=True)
    session.begin_nested()

    @event.listens_for(session, "after_transaction_end")
    def _restart_savepoint(sess, transaction):
        if transaction.nested and not transaction._parent.nested:
            sess.begin_nested()

    # Setup und Prüfungen der Tests arbeiten bewusst mandantenübergreifend: ausdrücklicher
    # Systemkontext wie ein Job (seit 1.14 sähe eine Session ohne Kontext unter RLS nichts). Routen
    # binden darin wie in Produktion ihren Mandanten (Wrapper unten); Anfragen über TestClient
    # bekommen die Session ohne diesen Kontext (_RequestScopedOverrides).
    from app.core.tenant_scope import bind_system_scope

    bind_system_scope(session, "test:setup")

    if os.environ.get("HOCX_TEST_RLS") == "1":
        from app.core.tenant_scope import SYSTEM_SCOPE_KEY, TENANT_SCOPE_KEY, _apply, _apply_system

        @event.listens_for(session, "after_begin")
        def _forget_stale_scope(sess, _transaction, connection):
            # In Produktion endet set_config(..., true) mit dem Commit. Hier gibt ein Commit nur den
            # SAVEPOINT frei, die äussere Transaktion bleibt - eine nach dem Commit aufgehobene
            # Bindung (bind_tenant_scope(db, None) in Jobs) bliebe sonst auf der Verbindung stehen.
            if sess.info.get(TENANT_SCOPE_KEY) is None:
                _apply(connection, None)
            if sess.info.get(SYSTEM_SCOPE_KEY) is None:
                _apply_system(connection, None)

    try:
        yield session
    finally:
        session.close()
        outer_transaction.rollback()
        connection.close()


def pytest_configure(config):
    config.addinivalue_line("markers", "admin_gate: Test prüft das Admin-Gate selbst (kein automatisches Öffnen)")
    config.addinivalue_line("markers", "db_role_guard: Test prüft den Start-Check der Datenbankrolle selbst")
    config.addinivalue_line(
        "markers",
        "serial: nicht parallel ausführbar (tauscht die Test-Datenbank aus o. ä.) - scripts/pytest-parallel.sh "
        "führt diese Tests nach dem parallelen Durchgang seriell auf der Vorlage-Datenbank aus",
    )
    config.addinivalue_line(
        "markers",
        "owner_setup(reason): Testvorbereitung braucht Rechte, die die Laufzeitrolle bewusst nicht hat "
        "(z. B. append-only-Protokolle, Migration 0370) - im RLS-Testmodus übersprungen",
    )


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config, items):
    """CI-Shards (HOCX_TEST_SHARD=k/n, tests/_sharding.py) - vor der Marker-Auswahl (-m), damit
    der parallele und der serielle Durchgang dieselbe Dateizuteilung sehen. Danach im
    RLS-Testmodus die Tests mit Marker owner_setup überspringen."""
    from tests._sharding import select_shard

    select_shard(config, items)
    if os.environ.get("HOCX_TEST_RLS") != "1":
        return
    for item in items:
        marker = item.get_closest_marker("owner_setup")
        if marker is not None:
            reason = marker.kwargs.get("reason") or (marker.args[0] if marker.args else "Setup braucht die Eigentümerrolle")
            item.add_marker(pytest.mark.skip(reason=f"RLS-Testmodus: {reason}"))


@pytest.fixture(autouse=True)
def _admin_gate_open(request, monkeypatch):
    """Das Admin-Gate (app/core/admin_gate.py) ist ausserhalb der Entwicklung ohne Secret
    geschlossen - die Testsuite läuft mit dem Default HOCX_ENVIRONMENT=production. Die
    bestehenden Admin-Tests prüfen die Routen selbst, nicht den Einstieg; für sie ist das Gate
    offen wie in der Entwicklung. Tests mit `@pytest.mark.admin_gate` prüfen das Gate selbst
    (tests/test_admin_gate.py)."""
    if request.node.get_closest_marker("admin_gate") is None:
        from app.core import admin_gate

        monkeypatch.setattr(admin_gate, "gate_mode", lambda: admin_gate.MODE_OPEN)
        # Start ohne Admin-Domain/Gate-Secret erlauben (die Suite läuft als «production»)
        monkeypatch.setattr(admin_gate, "validate_startup", lambda: None)


@pytest.fixture(autouse=True)
def _db_role_guard_open(request, monkeypatch):
    """Der Start-Check der Datenbankrolle (app/core/db_role_guard.py) bricht in Produktion ohne
    APP_DATABASE_URL bzw. mit einer Superuser-Rolle ab. Die Suite läuft als «production» und
    (ausser im RLS-Testmodus) als Owner - für den Lifespan-Smoke-Test ist die Prüfung deshalb aus.
    tests/test_db_role_guard.py prüft sie selbst (Marker `db_role_guard`)."""
    if request.node.get_closest_marker("db_role_guard") is None:
        from app.core import db_role_guard

        monkeypatch.setattr(db_role_guard, "validate_startup", lambda *args, **kwargs: None)


# --- RLS-Testmodus -------------------------------------------------------------------------
# HOCX_TEST_RLS=1 (zusammen mit APP_DATABASE_URL auf die Rolle hocx_app, sonst umgeht der
# Superuser jede Policy): jeder direkte Aufruf einer Routenfunktion aus app.api.routes läuft unter
# dem Mandanten des übergebenen CurrentUser, wie in Produktion nach get_optional_current_user.
# Setup und Prüfungen der Tests bleiben unbeschränkt. So prüft die ganze bestehende Suite, dass
# die Row-Level-Security (Migration 0132_tenant_rls) keine Funktion bricht.
if os.environ.get("HOCX_TEST_RLS") == "1":
    import functools
    import importlib
    import inspect
    import pkgutil

    import app.api.routes as _routes_package
    from app.core.security import CurrentUser
    from app.core.tenant_scope import _apply as _apply_scope
    from app.core.tenant_scope import bind_tenant_scope, bound_tenant_id

    def _scope_args(args, kwargs):
        values = [*args, *kwargs.values()]
        user = next((value for value in values if isinstance(value, CurrentUser)), None)
        session = next((value for value in values if isinstance(value, Session)), None)
        return user, session

    _UNCHANGED = object()

    def _enter(session: Session, user: CurrentUser):
        previous = bound_tenant_id(session)
        if previous == user.current_tenant_id:
            return _UNCHANGED  # verschachtelter Aufruf innerhalb derselben "Anfrage"
        # Frische Sicht wie in einer neuen Anfrage: nichts aus der Identity-Map des Setups.
        session.flush()
        session.expire_all()
        bind_tenant_scope(session, user.current_tenant_id)
        return previous

    def _leave(session: Session, previous) -> None:
        if previous is _UNCHANGED:
            return
        try:
            bind_tenant_scope(session, previous)
            # Die äussere Testtransaktion endet nie (anders als in Produktion, wo set_config(...,
            # true) mit dem Commit verfällt) - deshalb auch ausserhalb einer Session-Transaktion
            # direkt auf der Verbindung zurücksetzen.
            _apply_scope(session.connection(), previous)
        except Exception:  # abgebrochene Transaktion: der Test räumt selbst auf
            if previous is None:
                session.info.pop("rls_tenant_id", None)

    def _wrap(function):
        if inspect.iscoroutinefunction(function):
            @functools.wraps(function)
            async def async_wrapper(*args, **kwargs):
                user, session = _scope_args(args, kwargs)
                if user is None or session is None:
                    return await function(*args, **kwargs)
                previous = _enter(session, user)
                try:
                    return await function(*args, **kwargs)
                finally:
                    _leave(session, previous)

            return async_wrapper

        @functools.wraps(function)
        def wrapper(*args, **kwargs):
            user, session = _scope_args(args, kwargs)
            if user is None or session is None:
                return function(*args, **kwargs)
            previous = _enter(session, user)
            try:
                return function(*args, **kwargs)
            finally:
                _leave(session, previous)

        return wrapper

    for _module_info in pkgutil.iter_modules(_routes_package.__path__):
        _module = importlib.import_module(f"{_routes_package.__name__}.{_module_info.name}")
        for _name, _value in list(vars(_module).items()):
            if inspect.isfunction(_value) and _value.__module__ == _module.__name__ and not _name.startswith("__"):
                setattr(_module, _name, _wrap(_value))


    # --- Anfragen über TestClient (dependency_overrides) --------------------------------------
    # Tests reichen die Fixture-Session per ``app.dependency_overrides[get_db] = lambda: db`` an die
    # App. Deren Systemkontext «test:setup» darf die Anfrage nicht erben - sonst fiele nie auf, dass
    # ein Pfad seinen eigenen Kontext nicht setzt (RLS fail-closed, 1.14). Darum, ohne jede Testdatei
    # anzufassen: ein get_db-Override gibt die Session für die Dauer der Anfrage ohne Mandanten- und
    # Systemkontext heraus; überschriebene Konto-Abhängigkeiten (get_current_user, …) binden wie
    # get_optional_current_user den Mandanten des Kontos, get_current_admin den Systemkontext
    # «platform_admin» wie admin_security. Danach gilt wieder der Kontext der Fixture.
    from collections.abc import Generator

    from fastapi import Depends

    from app.core import admin_security as _admin_security
    from app.core import security as _security
    from app.core.db import get_db as _get_db
    from app.core.tenant_scope import _restore, bind_system_scope, system_scope_reason

    _USER_DEPENDENCIES = {
        _security.get_current_user, _security.get_optional_current_user,
        _security.get_current_user_passive, _security.get_optional_current_user_passive,
    }
    _ADMIN_DEPENDENCIES = {
        getattr(_admin_security, name) for name in ("get_current_admin", "get_optional_current_admin", "require_admin_write", "require_admin_owner")
        if hasattr(_admin_security, name)
    }

    def _request_db(original):
        def request_db():
            produced = original()
            generator = produced if isinstance(produced, Generator) else None
            session = next(generator) if generator is not None else produced
            tenant, reason = bound_tenant_id(session), system_scope_reason(session)
            bind_tenant_scope(session, None)
            bind_system_scope(session, None)
            try:
                yield session
            finally:
                _restore(session, tenant, reason)
                if generator is not None:
                    generator.close()

        request_db._rls_wrapped = True
        return request_db

    def _bound_user(original):
        def bound_user(db: Session = Depends(_get_db)):
            user = original()
            if user is not None and getattr(user, "current_tenant_id", None) is not None:
                bind_tenant_scope(db, user.current_tenant_id)
            return user

        bound_user._rls_wrapped = True
        return bound_user

    def _bound_admin(original):
        def bound_admin(db: Session = Depends(_get_db)):
            admin = original()
            if admin is not None:
                bind_system_scope(db, "platform_admin")
            return admin

        bound_admin._rls_wrapped = True
        return bound_admin

    def _wrap_override(key, value):
        if getattr(value, "_rls_wrapped", False) or not callable(value):
            return value
        try:
            takes_args = bool(inspect.signature(value).parameters)
        except (TypeError, ValueError):
            return value
        if takes_args:
            return value  # eigene Abhängigkeiten: der Test bestimmt den Kontext selbst
        if key is _get_db:
            return _request_db(value)
        if key in _USER_DEPENDENCIES:
            return _bound_user(value)
        if key in _ADMIN_DEPENDENCIES:
            return _bound_admin(value)
        return value

    class _RequestScopedOverrides(dict):
        def __setitem__(self, key, value):
            super().__setitem__(key, _wrap_override(key, value))

        def update(self, *args, **kwargs):
            for key, value in dict(*args, **kwargs).items():
                self[key] = value

        def setdefault(self, key, default=None):
            if key not in self:
                self[key] = default
            return self[key]

    def _install_overrides(fastapi_app) -> None:
        if not isinstance(fastapi_app.dependency_overrides, _RequestScopedOverrides):
            fastapi_app.dependency_overrides = _RequestScopedOverrides(fastapi_app.dependency_overrides)

    from app.main import app as _main_app

    _install_overrides(_main_app)
    try:
        from app.claude_access.connector_app import api as _connector_api

        _install_overrides(_connector_api)
    except Exception:  # noqa: BLE001 - Connector-App nicht importierbar: ihre Tests laufen dann ohnehin nicht
        pass


    # --- Eigene Sessions der Tests ------------------------------------------------------------
    # Parallelitäts-, Backup- und Storage-Tests öffnen eigene Sessions (SessionLocal(),
    # Session(bind=engine)), um zwei Anfragen bzw. einen Job nachzustellen, und rufen damit Services
    # direkt auf. Sie prüfen Sperren und Abläufe, nicht die Mandantenbindung; bis 1.13 liefen sie
    # ohne Kontext unbeschränkt. Seit 1.14 (RLS fail-closed) bekommt eine Session, die direkt aus
    # einer Testdatei auf der App-Engine entsteht, deshalb den Systemkontext «test:session».
    # Sessions, die der App-Code selbst öffnet (SessionLocal() in app/), bleiben ohne Kontext - dort
    # soll ein fehlender Kontext weiterhin auffallen. Eine Bindung im Test (bind_tenant_scope …)
    # geht wie immer vor.
    import sys as _sys
    from pathlib import Path as _Path

    from app.core.db import engine as _app_engine

    _TESTS_DIR = str(_Path(__file__).resolve().parent)
    _original_session_init = Session.__init__

    def _created_by_test_code() -> bool:
        frame = _sys._getframe(2)
        while frame is not None:
            filename = frame.f_code.co_filename
            if "sqlalchemy" in filename or filename == __file__:
                frame = frame.f_back
                continue
            return filename.startswith(_TESTS_DIR)
        return False

    def _session_init(self, *args, **kwargs):
        _original_session_init(self, *args, **kwargs)
        bind = kwargs.get("bind", args[0] if args else None)
        bound_engine = getattr(bind, "engine", bind)
        if bound_engine is _app_engine and _created_by_test_code():
            from app.core.tenant_scope import SYSTEM_SCOPE_KEY as _SYSTEM_KEY

            self.info.setdefault(_SYSTEM_KEY, "test:session")

    Session.__init__ = _session_init

    # Dasselbe für rohe Verbindungen aus Testdateien (engine.connect()/engine.begin() zum Anlegen,
    # Prüfen und Aufräumen in Parallelitätstests): Systemkontext nur transaktionslokal - zu Beginn jeder
    # Transaktion dieser Verbindung (set_config(..., true)). Er endet mit Commit/Rollback, über den
    # Pool gelangt nichts an App-Code (Security-Review 1.14). Verbindungen aus app/ bleiben unverändert.
    _original_engine_connect = _app_engine.connect

    def _system_on_begin(connection) -> None:
        with connection.connection.dbapi_connection.cursor() as cursor:
            cursor.execute("SELECT set_config('app.rls_system', 'test:connection', true)")

    def _engine_connect(*args, **kwargs):
        connection = _original_engine_connect(*args, **kwargs)
        if _created_by_test_code():
            event.listen(connection, "begin", _system_on_begin)
        return connection

    _app_engine.connect = _engine_connect


# Nachladen abgelaufener Tenant-Objekte der Tests (tenant_b.id nach expire_all, während die Session an
# Mandant A gebunden ist oder ohne Kontext unter hocx_app läuft): seit 1.14 ist eine fremde
# Mandantenzeile per RLS unsichtbar, das Nachladen scheiterte mit ObjectDeletedError. Nur dieses
# Nachladen bereits geladener Tenant-Objekte läuft im Systemkontext - Abfragen der Tests und des
# App-Codes nicht. Gilt in beiden Modi (Tests wechseln auch als Eigentümerin per SET ROLE).
@event.listens_for(Session, "do_orm_execute")
def _refresh_tenant_objects_in_system(state):
    if not state.is_column_load:
        return None
    from app.core.tenant_scope import _apply, _apply_system, bound_tenant_id, system_scope_reason
    from app.models import Tenant

    if not any(mapper.class_ is Tenant for mapper in state.all_mappers):
        return None
    session = state.session
    tenant_id, reason = bound_tenant_id(session), system_scope_reason(session)
    if tenant_id is None and reason is not None:
        return None  # Systemkontext: sieht ohnehin alles
    connection = session.connection()
    _apply(connection, None)
    _apply_system(connection, "test:refresh")
    try:
        return state.invoke_statement().freeze()()
    finally:
        _apply(connection, tenant_id)
        _apply_system(connection, reason)
