"""Recovery-CLI für hocX-Backups - unabhängig vom laufenden Backend, von Redis und von einer
vorhandenen hocX-Datenbank. Alle Informationen kommen aus dem Borg-Repository.

    docker compose exec backup-worker python -m app.backup.cli <befehl> [optionen]
    # ohne laufendes Backend (neuer Server, Datenbank weg):
    docker compose run --rm --no-deps --entrypoint python backup-worker -m app.backup.cli <befehl>

Befehle (Details: --help je Befehl, Ablauf: docs-site/docs/technik/backup/restore.md):
  info              Repository erreichbar? Identität, Verschlüsselung, Grösse
  list              Wiederherstellungspunkte (aus dem Repository rekonstruiert)
  show              Metadaten eines Punkts (Version, Schema, Mandanten, Prüfsummen)
  verify            Dump und Objektinhalte eines Punkts gegen ihre SHA-256 prüfen
  restore-full      Punkt in eine NEUE Datenbank und einen gewählten Objektspeicher wiederherstellen
  swap-database     wiederhergestellte Datenbank an die Stelle der Live-Datenbank setzen
  erasure-journal   Löschjournal im Repository anzeigen (show) oder nachträglich auf eine Datenbank
                    anwenden (apply) - Handgriff nach einem Restore ohne Replay, siehe RUNBOOK 15
  init              neues Repository anlegen (nur bei der Ersteinrichtung)
  export-key        Repository-Schlüssel sichern (Papier/Datei)
  compact           Speicher freigeben (nur mit Wartungsschlüssel, nie im Normalbetrieb)
  break-lock        verwaisten Repository-Lock entfernen
  enqueue-backup    Backup-Auftrag anlegen und optional auf das Ende warten (braucht die hocX-DB)
  record-drill      Notfallübung mit Beginn und Ende festhalten (Wiederherstellungsdauer, braucht die hocX-DB)

Mehrere Ziele (1.14): ``--target N`` (vor dem Befehl) wählt das Backup-Ziel (Default 1 = BACKUP_*,
weitere aus BACKUP_TARGET<N>_*), z. B. ``... -m app.backup.cli --target 2 list``.

Exit-Codes: 0 ok, 1 Fehler, 2 Prüfung mit Befund (auch: Löschungen fehlgeschlagen oder Mandanten zurückgehalten),
3 kein Löschjournal im Repository (erasure-journal show).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

from app.backup import erasure_export
from app.backup.borg import Borg, BorgError
from app.backup.config import MAX_TARGETS, BackupConfig, BackupConfigError, load_config
from app.backup.pgtools import PgTarget, PgToolError, PgTools, validate_db_name
from app.backup.repository import RepositoryView
from app.backup.restore_core import (
    RestoreError,
    configure_restored_database,
    ensure_app_roles,
    ensure_empty_generation,
    ensure_s3_backup,
    load_restore_point,
    reference_report,
    restore_database,
    restore_objects,
    restored_keys_from_manifest,
    run_alembic_upgrade,
    schema_compatibility,
    verify_stream,
)
from app.core.objstore_client import ProfileConfig, S3Backend, encrypt_credential


def _print(data: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    elif isinstance(data, dict):
        for key, value in data.items():
            print(f"{key}: {value}")
    else:
        print(data)


def _secret(value: str | None, file_value: str | None, name: str) -> str | None:
    if file_value:
        return Path(file_value).read_text(encoding="utf-8").strip()
    if value:
        return value
    env_file = os.environ.get(f"{name}_FILE")
    if env_file:
        return Path(env_file).read_text(encoding="utf-8").strip()
    return os.environ.get(name)


def _database_url(args: argparse.Namespace) -> str:
    if getattr(args, "database_url", None) and getattr(args, "database_url_file", None):
        raise SystemExit("Nur eine von --database-url und --database-url-file angeben")
    if args.database_url:
        from sqlalchemy.engine import make_url

        try:
            has_password = bool(make_url(args.database_url).password)
        except Exception:  # noqa: BLE001 - ungültige URL meldet PgTarget mit klarer Meldung
            has_password = False
        if has_password:
            print("WARNUNG: --database-url enthält ein Passwort - es steht in der Prozessliste und der Shell-History. "
                  "Besser --database-url-file oder DATABASE_URL_FILE verwenden.", file=sys.stderr)
    url = args.database_url or _secret(None, getattr(args, "database_url_file", None), "DATABASE_URL")
    if not url:
        raise SystemExit("Datenbankserver unbekannt: --database-url oder DATABASE_URL(_FILE) setzen")
    return url


def _config(args: argparse.Namespace) -> BackupConfig:
    config = load_config(int(getattr(args, "target", 1) or 1))
    if getattr(args, "repository", None):
        config = replace(config, repository_url_override=args.repository)
    config.validate()
    return config


def _confirm(args: argparse.Namespace, question: str) -> None:
    if getattr(args, "yes", False):
        return
    answer = input(f"{question} [ja/NEIN] ").strip().lower()
    if answer not in ("ja", "yes"):
        raise SystemExit("Abgebrochen")


# --- Befehle ----------------------------------------------------------------------------------


def cmd_info(args: argparse.Namespace) -> int:
    config = _config(args)
    borg = Borg(config)
    try:
        info = borg.repo_info()
    finally:
        borg.close()
    repo = info.get("repository", {})
    data = {
        "repository": config.redacted_repository(), "repository_id": repo.get("id"),
        "repository_id_pinned_ok": None if not config.expected_repository_id else repo.get("id") == config.expected_repository_id,
        "encryption": (info.get("encryption") or {}).get("mode"), "stored_bytes": (info.get("cache") or {}).get("stats", {}).get("unique_csize"),
        "borg": borg.version(),
    }
    _print(data, args.json)
    return 0 if data["repository_id_pinned_ok"] is not False else 1


def cmd_list(args: argparse.Namespace) -> int:
    config = _config(args)
    borg = Borg(config)
    try:
        view = RepositoryView(borg)
        points = view.restore_points(include_invalid=args.all)
        rows = []
        for point in points:
            row: dict[str, Any] = {"archive": point.name, "snapshot_at": point.snapshot_at.isoformat(), "invalid": point.invalid}
            if args.details:
                try:
                    metadata = view.read_metadata(point.name)
                    row.update({"app_version": metadata.get("app_version"), "alembic_revision": metadata.get("alembic_revision"),
                                "objects": metadata.get("object_count"), "missing_objects": metadata.get("missing_objects"),
                                "trigger": metadata.get("trigger")})
                except Exception as exc:  # noqa: BLE001 - CLI zeigt jeden Befund an
                    row["error"] = str(exc)
            rows.append(row)
    finally:
        borg.close()
    if args.json:
        _print(rows, True)
    elif args.tsv:
        # Für scripts/lib/restore_from_backup.sh: Archiv, Zeitpunkt, Version, Objekte, ungültig
        for row in rows:
            print("\t".join(str(row.get(key) if row.get(key) is not None else "") for key in ("archive", "snapshot_at", "app_version", "objects", "invalid")))
    else:
        for row in rows:
            print("  ".join(f"{k}={v}" for k, v in row.items()))
        print(f"{len(rows)} Wiederherstellungspunkte")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    config = _config(args)
    borg = Borg(config)
    try:
        metadata = load_restore_point(RepositoryView(borg), args.archive)
    finally:
        borg.close()
    metadata["schema_compatibility"] = schema_compatibility(metadata.get("alembic_revision"))
    if args.schema_state:
        # same | upgrade (älter, wird nach dem Restore migriert) | newer/unknown (passendes Image nötig)
        print(metadata["schema_compatibility"]["state"])
        return 0
    _print(metadata, True)
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    config = _config(args)
    borg = Borg(config)
    work = config.staging_dir / f"cli-verify-{uuid.uuid4().hex}"
    try:
        view = RepositoryView(borg)
        metadata = load_restore_point(view, args.archive)
        work.mkdir(parents=True, exist_ok=True)
        dump = work / "dump.pgdump"
        view.download(args.archive, "db/hocx.pgdump", dump, expected_sha256=metadata["db_dump_sha256"], max_bytes=config.staging_max_bytes)
        dump.unlink()
        report = verify_stream(view, args.archive, metadata, work)
    finally:
        import shutil

        shutil.rmtree(work, ignore_errors=True)
        borg.close()
    _print({"dump_sha256_ok": True, **report}, args.json)
    return 0 if report["ok"] else 2


_S3_TARGET_OPTIONS = ("s3_endpoint", "s3_bucket", "s3_abgabebox_bucket", "s3_prefix", "s3_access_key_file", "s3_secret_key_file")


def _apply_local_s3(args: argparse.Namespace) -> None:
    """--local-s3: Ziel ist das lokale Garage dieser Installation, mit denselben Werten, die das
    Backend für sein eingebautes Profil «Lokales S3» nutzt (LOCAL_S3_*, Compose-Defaults)."""
    if args.s3_provider != "s3_compatible" or any(getattr(args, name) for name in _S3_TARGET_OPTIONS):
        raise SystemExit("--local-s3 nicht zusammen mit --s3-provider/--s3-endpoint/--s3-bucket/... angeben")
    args.s3_provider = "garage_local"
    args.s3_endpoint = os.environ.get("LOCAL_S3_ENDPOINT", "").strip() or "http://local-s3:3900"
    args.s3_region = os.environ.get("LOCAL_S3_REGION", "").strip() or "garage"
    args.s3_bucket = os.environ.get("LOCAL_S3_BUCKET", "").strip() or "hocx-main"
    args.s3_abgabebox_bucket = os.environ.get("LOCAL_S3_ABGABEBOX_BUCKET", "").strip() or "hocx-abgabebox"
    args.s3_prefix = "hocx"  # wie storage_profile_service.ensure_local_profile
    args.s3_addressing = "path"
    args.s3_insecure = True  # internes Docker-Netz, Klartext-HTTP wie beim eingebauten Profil


def _target_backend(args: argparse.Namespace, generation: int) -> tuple[Any, dict[str, Any]]:
    """Ziel-Objektspeicher aus den CLI-Angaben. Liefert Backend und die Profilwerte für die
    wiederhergestellte Datenbank (Zugangsdaten mit STORAGE_CREDENTIALS_KEY verschlüsselt)."""
    credentials_key = _secret(None, None, "STORAGE_CREDENTIALS_KEY")
    if not credentials_key:
        raise SystemExit("STORAGE_CREDENTIALS_KEY(_FILE) fehlt - damit werden die S3-Zugangsdaten in der Datenbank verschlüsselt")
    restricted: tuple[str | None, str | None] = (None, None)
    readonly: tuple[str | None, str | None] = (None, None)
    if args.local_s3:
        access_key = _secret(None, None, "LOCAL_S3_ACCESS_KEY")
        secret_key = _secret(None, None, "LOCAL_S3_SECRET_KEY")
        if not (access_key and secret_key):
            raise SystemExit("--local-s3 braucht LOCAL_S3_ACCESS_KEY und LOCAL_S3_SECRET_KEY(_FILE)")
        # Eingeschränkter Schlüssel der Abgabebox: ohne ihn ergänzt das Backend ihn beim Start.
        restricted = (_secret(None, None, "LOCAL_S3_ABGABEBOX_ACCESS_KEY") or None,
                      _secret(None, None, "LOCAL_S3_ABGABEBOX_SECRET_KEY") or None)
        # Nur-Lese-Schlüssel des Foto-Workers (Security-Audit M21): ebenso, sonst ergänzt ihn das Backend
        readonly = (_secret(None, None, "LOCAL_S3_PHOTO_WORKER_ACCESS_KEY") or None,
                    _secret(None, None, "LOCAL_S3_PHOTO_WORKER_SECRET_KEY") or None)
    else:
        access_key = _secret(None, args.s3_access_key_file, "RESTORE_S3_ACCESS_KEY")
        secret_key = _secret(None, args.s3_secret_key_file, "RESTORE_S3_SECRET_KEY")
    if not (args.s3_bucket and access_key and secret_key):
        raise SystemExit("--s3-bucket sowie Zugangsdaten (--s3-access-key-file/--s3-secret-key-file) sind nötig")
    config = ProfileConfig(
        profile_id=0, generation=generation, provider=args.s3_provider, endpoint_url=args.s3_endpoint or None, region=args.s3_region,
        bucket=args.s3_bucket, abgabebox_bucket=args.s3_abgabebox_bucket or None, prefix=args.s3_prefix or "",
        addressing_style=args.s3_addressing, access_key=access_key, secret_key=secret_key, tls_verify=not args.s3_insecure,
    )
    profile = {"public_id": uuid.uuid4(), "name": args.profile_name or f"Wiederherstellung {args.s3_bucket}", "provider": args.s3_provider,
               "endpoint_url": config.endpoint_url, "region": config.region, "bucket": config.bucket, "abgabebox_bucket": config.abgabebox_bucket,
               "prefix": config.prefix, "addressing_style": config.addressing_style,
               "access_key_enc": encrypt_credential(access_key, credentials_key), "secret_key_enc": encrypt_credential(secret_key, credentials_key),
               "restricted_access_key_enc": encrypt_credential(restricted[0], credentials_key) if restricted[0] else None,
               "restricted_secret_key_enc": encrypt_credential(restricted[1], credentials_key) if restricted[1] else None,
               "readonly_access_key_enc": encrypt_credential(readonly[0], credentials_key) if readonly[0] else None,
               "readonly_secret_key_enc": encrypt_credential(readonly[1], credentials_key) if readonly[1] else None,
               "tls_verify": config.tls_verify, "ca_bundle_pem": None}
    return S3Backend(config), profile


def _use_builtin_local_profile(database_url: str, profile: dict[str, Any]) -> bool:
    """--local-s3: das eingebaute Profil «Lokales S3» der Sicherung weiterverwenden (gleiche
    public_id -> configure_restored_database aktualisiert es), statt ein zweites Garage-Profil
    anzulegen, das das Backend beim Start nicht als seines erkennt. True = eines gefunden."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.pool import NullPool

    engine = create_engine(database_url, poolclass=NullPool, hide_parameters=True)
    try:
        with engine.connect() as conn:
            row = conn.execute(text(
                "SELECT public_id, name FROM storage_profile WHERE provider = 'garage_local' AND is_builtin ORDER BY id LIMIT 1"
            )).first()
    finally:
        engine.dispose()
    if row is None:
        profile["name"] = "Lokales S3 (Garage)"  # = storage_profile_service.LOCAL_PROFILE_NAME
        return False
    profile["public_id"], profile["name"] = row.public_id, row.name
    return True


def _insert_maintenance(database_url: str) -> None:
    from sqlalchemy import create_engine, text
    from sqlalchemy.pool import NullPool

    engine = create_engine(database_url, poolclass=NullPool, hide_parameters=True)
    try:
        with engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO maintenance_window (kind, block_scope, state, reason_code, affected_features, source_job_type, started_at, internal_note)
                SELECT 'full', 'all', 'active', 'backup_restore', '["all"]'::jsonb, 'backup_restore_cli', NOW(),
                       'Wiederherstellung per Recovery-CLI - nach Prüfung im Admin-Portal (System -> Wartung) freigeben'
                WHERE NOT EXISTS (SELECT 1 FROM maintenance_window WHERE source_job_type = 'backup_restore_cli' AND state = 'active')
            """))  # Fortsetzung (--resume): keine zweite Wartung
    finally:
        engine.dispose()


_DB_COMPLETE_MARKER = "hocx-restore-database-complete"


def _database_comment(pg: PgTools, name: str) -> str:
    return pg.psql(f"SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = '{validate_db_name(name)}';", database="postgres")


def cmd_restore_full(args: argparse.Namespace) -> int:
    skip_reason = _skip_reason(args)  # fehlende Begründung vor jedem Zugriff ablehnen
    gap_reason = _gap_reason(args)
    if args.local_s3:
        _apply_local_s3(args)  # widersprüchliche Zielangaben vor jedem Zugriff ablehnen
    config = _config(args)
    target = PgTarget.from_url(_database_url(args))
    db_name = validate_db_name(args.target_db)
    borg = Borg(config)
    work = config.staging_dir / f"cli-restore-{uuid.uuid4().hex}"
    report: dict[str, Any] = {"archive": args.archive, "target_db": db_name}
    try:
        from datetime import datetime

        view = RepositoryView(borg)
        metadata = load_restore_point(view, args.archive)
        # Löschjournal VOR jeder Änderung lesen: fehlt es, soll der Restore gar nicht erst beginnen,
        # ausser es wird ausdrücklich (mit Begründung) darauf verzichtet.
        snapshot_at = datetime.fromisoformat(str(metadata["snapshot_at"]))
        journal, journal_gap = _load_journal(borg, args.erasure_journal_archive, point_at=snapshot_at, gap_reason=gap_reason,
                                             needed=skip_reason is None)
        if journal is None and skip_reason is None:
            print("FEHLER: Im Repository gibt es kein Löschjournal (alle Sicherungen stammen von vor hocX 1.7, oder der Export ist "
                  "noch nie gelaufen) - Löschungen nach dem Sicherungspunkt können nicht erneut angewendet werden. Nichts verändert.\n"
                  "Für eine Sicherung vor 1.7 ist der bewusste Weg:\n"
                  "  restore-full … --skip-erasure-replay --skip-erasure-reason \"<Begründung, mind. 10 Zeichen>\"\n"
                  "Die Begründung steht danach im Audit-Log der wiederhergestellten Datenbank.", file=sys.stderr)
            return 1
        from app.services.erasure_journal import replay_since

        erasures = erasure_export.since(journal[1], replay_since(snapshot_at)) if journal is not None else []
        # Kandidaten (mit Überlappung vor dem Punkt); was davon wirklich nachzuspielen ist, zeigt erst
        # das Journal der wiederhergestellten Datenbank (erasure_journal.pending).
        report["erasure_journal"] = {"archive": journal[0] if journal else None, "candidates": len(erasures),
                                     "kinds": _journal_summary("", erasures)["kinds"], "gap": journal_gap}
        ensure_s3_backup(metadata)
        compat = schema_compatibility(metadata.get("alembic_revision"))
        report["schema"] = compat
        if compat["state"] in ("newer", "unknown"):
            print(f"FEHLER: Backup-Schema {compat['revision']} ist dieser hocX-Version unbekannt - passendes Image verwenden.", file=sys.stderr)
            return 1
        if compat["state"] == "upgrade" and not args.allow_schema_upgrade:
            print(f"FEHLER: Backup hat Schema {compat['revision']}, Code erwartet {compat['head']}. Mit --allow-schema-upgrade wird nach dem "
                  "Restore kontrolliert migriert; sonst die zum Backup passende hocX-Version verwenden.", file=sys.stderr)
            return 1
        generation = args.generation or int((metadata.get("storage") or {}).get("generation") or 0) + 1
        backend, profile = _target_backend(args, generation)
        # Fortsetzung (--resume): eine vorhandene Zieldatenbank wird nur übernommen, wenn sie als
        # vollständig wiederhergestellt aus GENAU diesem Punkt markiert ist - sonst nichts anfassen.
        marker = f"{_DB_COMPLETE_MARKER}:{args.archive}"
        with PgTools(target) as pg:
            resume_db = bool(args.resume and pg.database_exists(db_name))
            if resume_db and _database_comment(pg, db_name) != marker:
                print(f"FEHLER: Zieldatenbank {db_name} existiert, ist aber nicht als vollständig aus {args.archive} wiederhergestellt "
                      "markiert (z. B. Abbruch während pg_restore). Nichts verändert - Datenbank prüfen und ggf. löschen, dann neu starten.",
                      file=sys.stderr)
                return 1
        if not resume_db:
            ensure_empty_generation(backend)
        print(f"Wiederherstellungspunkt {args.archive} (hocX {metadata.get('app_version')}, {metadata.get('object_count')} Objekte)")
        print(f"Ziel: Datenbank {db_name} auf {target.host}, Objekte nach {args.storage} (Generation {generation})"
              + (" - Fortsetzung: Datenbank bereits wiederhergestellt" if resume_db else ""))
        if skip_reason is not None:
            print(f"Löschjournal: bis zu {len(erasures)} Löschungen nach dem Sicherungspunkt werden NICHT erneut angewendet "
                  "(Begründung wird auditiert; die betroffenen Einträge gelten danach als verzichtet).")
        else:
            # Vor der Bestätigung zeigen, was gelöscht wird: das Journal kommt aus dem Repository, und
            # wer dort Archive anfügen kann, könnte auch ein falsches Journal anfügen (docs: sicherheit.md).
            print(f"Löschjournal {journal[0]}: bis zu {len(erasures)} Löschungen nach dem Sicherungspunkt werden erneut angewendet "
                  f"{report['erasure_journal']['kinds']}")
            if report["erasure_journal"]["kinds"].get("tenant") and not args.allow_tenant_erasure:
                print("  Einträge der Art «tenant» (ganze Mandanten) werden NICHT angewendet - dafür --allow-tenant-erasure angeben.")
        _confirm(args, "Fortfahren?")
        if resume_db:
            report["database"] = {"resumed": True}
        else:
            with PgTools(target) as pg:
                if not args.no_owner:
                    report["roles"] = ensure_app_roles(pg)
                report["database"] = restore_database(view, args.archive, metadata, pg, db_name, work, max_bytes=config.staging_max_bytes,
                                                      jobs=config.pg_restore_jobs, no_owner=args.no_owner)
                pg.psql(f"COMMENT ON DATABASE \"{db_name}\" IS '{marker}';", database="postgres")
        print("Datenbank wiederhergestellt, Objekte werden übertragen ...")
        objects = restore_objects(view, args.archive, metadata, backend, work, skip_existing=args.resume,
                                  progress=lambda v: print(f"  {v['contents_restored']} Inhalte, {v['bytes_restored'] // 1024 ** 2} MiB", flush=True))
        report["objects"] = objects
        restored_url = target.with_database(db_name).sqlalchemy_url()
        if compat["state"] == "upgrade":
            run_alembic_upgrade(restored_url)
            report["alembic_upgraded"] = True
        builtin = False
        if args.local_s3:
            builtin = not _use_builtin_local_profile(restored_url, profile)
            report["local_profile"] = "neu angelegt" if builtin else "aus der Sicherung weiterverwendet"
        report["configured"] = configure_restored_database(restored_url, profile=profile, generation=generation, note="CLI-Restore",
                                                           builtin=builtin)
        # Nach Schema-Upgrade und Speicherumstellung, vor Wartung und Referenzprüfung: die
        # Löschdienste der Anwendung laufen gegen die fertig konfigurierte Datenbank.
        try:
            report["erasures"] = _replay_erasure_journal(restored_url, erasures, archive=journal[0] if journal else None,
                                                         skip_reason=skip_reason, source="recovery-cli:restore-full",
                                                         allow_tenant=args.allow_tenant_erasure, gap=journal_gap,
                                                         confirm=lambda question: _confirm(args, question))
        except Exception as exc:  # noqa: BLE001 - CLI ohne Fehlerprotokoll: klar melden, nie still ohne Replay weitermachen
            print(f"FEHLER: Löschjournal konnte nicht angewendet werden ({type(exc).__name__}: {exc}). Die Datenbank {db_name} ist "
                  "wiederhergestellt, aber Löschungen nach dem Sicherungspunkt fehlen - nicht in Betrieb nehmen; mit --resume erneut "
                  "starten oder 'erasure-journal apply' ausführen.", file=sys.stderr)
            _print(report, True)
            return 1
        if not args.no_maintenance:
            _insert_maintenance(restored_url)
            report["maintenance"] = "aktiv - nach Prüfung im Admin-Portal freigeben"
        report["references"] = reference_report(restored_url, restored_keys_from_manifest(view, args.archive, metadata, work,
                                                                                          set(objects.get("corrupt") or [])))
    except _JournalGap as exc:
        _print_journal_gap(exc)
        return 1
    except (RestoreError, BorgError, PgToolError, BackupConfigError, erasure_export.ErasureJournalError) as exc:
        print(f"FEHLER: {exc}", file=sys.stderr)
        _print(report, True)
        return 1
    finally:
        import shutil

        shutil.rmtree(work, ignore_errors=True)
        borg.close()
    _print(report, True)
    ok = objects["ok"] and report["references"]["registry_without_object_count"] == int(metadata.get("missing_objects") or 0)
    _print_replay_problems(report["erasures"])
    if not report["erasures"]["replayed"]:
        print(f"WARNUNG: {report['erasures']['entries']} Löschungen nach dem Sicherungspunkt wurden bewusst NICHT erneut angewendet "
              "(auditiert). Nachholen: 'erasure-journal apply --since <Punkt>'.", file=sys.stderr)
    ok = ok and not report["erasures"].get("failed") and not report["erasures"].get("tenants_withheld")
    print("\nNächste Schritte: Anwendung stoppen, 'swap-database' ausführen (oder POSTGRES_DB auf die neue Datenbank setzen), "
          "Anwendung starten, im Admin-Portal prüfen und die Wartung freigeben.")
    return 0 if ok else 2


# --- Löschjournal (Datenschutz-Audit DEL-01) -----------------------------------------------------
#
# Ein Restore über die CLI kennt die laufende Datenbank nicht (sie ist im Katastrophenfall weg). Die
# Löschungen nach dem Sicherungspunkt kommen darum aus der Journal-Kopie im Repository
# (app/backup/erasure_export.py). Standard ist: anwenden. Überspringen nur ausdrücklich und mit
# Begründung - beides steht danach im Audit-Log der wiederhergestellten Datenbank.

EXIT_NO_JOURNAL = 3
_SKIP_REASON_MIN = 10


def _skip_reason(args: argparse.Namespace) -> str | None:
    """Geprüfte Begründung für --skip-erasure-replay, None wenn nicht übersprungen wird."""
    reason = (getattr(args, "skip_erasure_reason", None) or "").strip()
    if not getattr(args, "skip_erasure_replay", False):
        if reason:
            raise SystemExit("--skip-erasure-reason nur zusammen mit --skip-erasure-replay angeben")
        return None
    if len(reason) < _SKIP_REASON_MIN:
        raise SystemExit(f"--skip-erasure-replay braucht eine Begründung (--skip-erasure-reason, mindestens {_SKIP_REASON_MIN} Zeichen) - "
                         "sie steht danach im Audit-Log")
    return reason[:500]


def _journal_summary(name: str, entries: list[Any]) -> dict[str, Any]:
    kinds: dict[str, int] = {}
    for entry in entries:
        kinds[entry.kind] = kinds.get(entry.kind, 0) + 1
    return {"archive": name, "entries": len(entries), "kinds": kinds,
            "oldest": min((e.created_at for e in entries), default=None), "newest": max((e.created_at for e in entries), default=None)}


def _gap_reason(args: argparse.Namespace) -> str | None:
    """Geprüfte Begründung für --accept-journal-gap-reason, None wenn nicht angegeben."""
    reason = (getattr(args, "accept_journal_gap_reason", None) or "").strip()
    if not reason:
        return None
    if len(reason) < _SKIP_REASON_MIN:
        raise SystemExit(f"--accept-journal-gap-reason braucht eine Begründung mit mindestens {_SKIP_REASON_MIN} Zeichen - sie steht danach im Audit-Log")
    return reason[:500]


class _JournalGap(Exception):
    """Das Journal im Repository deckt den Restore nicht sicher ab (Security-Review 1.7, N4)."""


def _load_journal(borg: Borg, archive: str | None, *, point_at: Any, gap_reason: str | None,
                  needed: bool = True) -> tuple[tuple[str, list[Any]] | None, dict[str, Any] | None]:
    """Journal für einen Restore des Zeitpunkts ``point_at`` lesen. Zwei Lücken werden nicht still
    hingenommen, sondern nur mit ausdrücklicher Begründung (--accept-journal-gap-reason, auditiert):
    das jüngste Archiv ist unlesbar (ein älteres kennt die jüngsten Löschungen nicht), oder das
    Journal ist älter als der Punkt (es kann dessen spätere Löschungen nicht enthalten).
    ``needed=False`` (Replay wird ohnehin übersprungen): Lücken sind dann kein Hindernis."""
    gap: dict[str, Any] = {}
    skipped: list[str] = []
    if archive:
        journal: tuple[str, list[Any]] | None = (archive, erasure_export.read_archive(borg, archive))
    else:
        try:
            journal = erasure_export.read_latest(borg)
        except erasure_export.LatestJournalUnreadable as exc:
            if needed and gap_reason is None:
                raise _JournalGap(f"{exc}. Ein älteres Archiv kennt die jüngsten Löschungen nicht.") from exc
            journal = erasure_export.read_latest(borg, strict=False, skipped=skipped)
            gap["unreadable"] = skipped
    # Archivnamen tragen nur Sekunden: gegen den auf Sekunden gekürzten Punkt vergleichen.
    if journal is not None and point_at is not None and erasure_export.archive_time(journal[0]) < point_at.replace(microsecond=0):
        if needed and gap_reason is None:
            raise _JournalGap(f"Das Journal-Archiv {journal[0]} ist älter als der Punkt, der wiederhergestellt wird - "
                              "es kann dessen spätere Löschungen nicht enthalten.")
        gap["older_than_point"] = True
    if not gap:
        return journal, None
    gap["reason"] = gap_reason
    print(f"WARNUNG: Lücke im Löschjournal akzeptiert ({gap}).", file=sys.stderr)
    return journal, gap


def _print_journal_gap(exc: Exception) -> None:
    print(f"FEHLER: {exc}\nNichts verändert. Bewusst trotzdem fortfahren: --accept-journal-gap-reason \"<Begründung, mind. "
          f"{_SKIP_REASON_MIN} Zeichen>\" (wird auditiert), ein bestimmtes Archiv wählen (--erasure-journal-archive bzw. --archive) "
          "oder das Replay mit Begründung überspringen.", file=sys.stderr)


def _replay_erasure_journal(database_url: str, entries: list[Any], *, archive: str | None, skip_reason: str | None,
                            source: str, allow_tenant: bool = False, gap: dict[str, Any] | None = None,
                            confirm: Any = None) -> dict[str, Any]:
    """Wendet aus ``entries`` (Kandidaten aus dem Repository, auch verzichtete) an, was die Datenbank
    noch nicht kennt und nicht verzichtet ist (erasure_journal.pending), und übernimmt das Erledigte
    in deren Journal - oder hält den Verzicht fest. Einträge der Art ``tenant`` löschen ganze
    Mandanten: sie werden mit ID und Name angezeigt (auch bei --yes) und nur mit ``allow_tenant``
    angewendet. Braucht die Umgebung des backup-worker-Containers (App-Konfiguration)."""
    from sqlalchemy import bindparam, create_engine, text
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import NullPool

    from app.core.storage import get_object_store
    from app.services import erasure_journal
    from app.services.audit_service import AuditService

    engine = create_engine(database_url, poolclass=NullPool, hide_parameters=True)
    try:
        with Session(engine) as session, get_object_store().bound_to(engine.connect):
            # Claude-Zugriff: Tokens aus dem Sicherungsstand nie weiterverwenden (auch ohne Replay)
            erasure_journal.invalidate_claude_tokens(session)
            session.commit()
            pending = erasure_journal.pending(session, entries)
            carried = [entry for entry in entries if entry.waived_at is not None]
            if skip_reason is not None:
                # Verzicht: die Einträge der Objekte, die jetzt wieder da sind, werden gekennzeichnet
                # und von jedem späteren Replay ausgenommen; das Journal bleibt vollständig.
                waived = erasure_journal.waive_existing(session, pending, reason=skip_reason)
                waived_count = sum(1 for entry in waived if entry.waived_at is not None)
                copied = erasure_journal.copy_entries(session, carried + waived)
                session.commit()
                AuditService().log(session, action="backup.restore.erasures_not_replayed", actor_email=None, entity_type="backup",
                                   details={"source": source, "archive": archive, "entries": len(pending), "waived": waived_count,
                                            "reason": skip_reason, "journal_gap": gap})
                return {"replayed": False, "reason": skip_reason, "entries": len(pending), "waived": waived_count, "copied": copied,
                        "archive": archive}
            tenant_ids = [entry.subject_public_id for entry in pending if entry.kind == "tenant"]
            tenants = [{"id": str(row.public_id), "name": row.name} for row in session.execute(
                text("SELECT public_id, name FROM tenant WHERE public_id IN :ids ORDER BY name").bindparams(bindparam("ids", expanding=True)),
                {"ids": tenant_ids})] if tenant_ids else []
            withheld: list[dict[str, str]] = []
            if tenants:
                # Immer anzeigen, auch bei --yes: ein Journal aus dem Repository darf nie unbesehen
                # ganze Mandanten löschen (Security-Review 1.7, N3).
                print(f"ACHTUNG: Das Löschjournal verlangt die endgültige Löschung von {len(tenants)} Mandanten:", file=sys.stderr)
                for tenant in tenants:
                    print(f"  {tenant['id']}  {tenant['name']}", file=sys.stderr)
                if not allow_tenant:
                    withheld = tenants
                    print("Diese Mandanten werden NICHT gelöscht (kein --allow-tenant-erasure). Nachholen nach Prüfung: "
                          "'erasure-journal apply --since <Punkt> --allow-tenant-erasure'.", file=sys.stderr)
                elif confirm is not None:
                    confirm("Diese Mandanten samt allen Daten endgültig löschen?")
            resolved: list[Any] = []
            result = erasure_journal.apply(session, pending, skip_kinds=("tenant",) if withheld else (), resolved=resolved)
            copied = erasure_journal.copy_entries(session, carried + resolved)
            session.commit()
            AuditService().log(session, action="backup.restore.erasures_replayed", actor_email=None, entity_type="backup",
                               details={"source": source, "archive": archive, "entries": len(pending), "journal_gap": gap,
                                        "tenants_erased": [] if withheld else [tenant["id"] for tenant in tenants],
                                        "tenants_withheld": [tenant["id"] for tenant in withheld],
                                        **{k: result[k] for k in ("applied", "missing", "failed", "skipped", "relinked")}},
                               outcome="failure" if result["failed"] else "success")
            return {"replayed": True, "entries": len(pending), "copied": copied, "archive": archive, "tenants_withheld": withheld, **result}
    finally:
        engine.dispose()


def _print_replay_problems(result: dict[str, Any]) -> None:
    for label, key in (("NICHT erneut gelöscht (Fehler, Einzelheiten im Fehlerprotokoll der Datenbank)", "failures"),
                       ("belassen, weil nach der Löschung neu verknüpft", "relinked_items")):
        for item in result.get(key) or []:
            print(f"WARNUNG: {item['kind']} {item['id']} {label}: {item['reason']}", file=sys.stderr)


def cmd_erasure_journal(args: argparse.Namespace) -> int:
    from app.backup.manifest import parse_rp_name

    skip_reason = None
    since = None
    if args.action == "apply":
        if not args.since:
            raise SystemExit("apply braucht --since: Zeitpunkt (ISO, mit Zeitzone) oder Name des wiederhergestellten Punkts (hocx-rp-…)")
        parsed = parse_rp_name(args.since)
        if parsed is not None:
            since = parsed[0]
        else:
            from datetime import datetime

            try:
                since = datetime.fromisoformat(args.since)
            except ValueError as exc:
                raise SystemExit(f"--since ist weder ein Zeitpunkt noch ein Wiederherstellungspunkt: {args.since}") from exc
            if since.tzinfo is None:
                raise SystemExit("--since braucht eine Zeitzone (z. B. 2026-11-28T03:15:00+00:00)")
    gap_reason = _gap_reason(args)
    config = _config(args)
    borg = Borg(config)
    gap = None
    try:
        # show: nur lesen, ohne Zeitvergleich; apply: wie restore-full (jüngstes Archiv lesbar, nicht älter als der Punkt).
        found, gap = _load_journal(borg, args.archive, point_at=since if args.action == "apply" else None, gap_reason=gap_reason)
    except _JournalGap as exc:
        _print_journal_gap(exc)
        return 1
    except erasure_export.ErasureJournalError as exc:
        print(f"FEHLER: {exc}", file=sys.stderr)
        return 1
    finally:
        borg.close()
    if found is None:
        print("Im Repository gibt es kein Löschjournal (Sicherungen vor hocX 1.7 oder Export noch nie gelaufen).", file=sys.stderr)
        return EXIT_NO_JOURNAL
    name, entries = found
    if args.action == "show":
        summary = _journal_summary(name, entries)
        summary["waived"] = sum(1 for entry in entries if entry.waived_at is not None)
        _print(summary, args.json)
        return 0
    from app.services.erasure_journal import replay_since

    # Kandidaten mit Überlappung vor dem Zeitpunkt (Löschungen, die den Punkt überspannten); angewendet
    # wird nur, was das Journal der Zieldatenbank noch nicht kennt und nicht verzichtet ist.
    selected = erasure_export.since(entries, replay_since(since))
    database_url = _database_url(args)
    target = PgTarget.from_url(database_url)
    print(f"Löschjournal {name}: bis zu {len(selected)} Löschungen seit {since.isoformat()} werden auf {target.database} ({target.host}) "
          f"erneut angewendet {_journal_summary(name, selected)['kinds']}.")
    _confirm(args, "Fortfahren?")
    result = _replay_erasure_journal(target.sqlalchemy_url(), selected, archive=name, skip_reason=skip_reason, source="recovery-cli:apply",
                                     allow_tenant=args.allow_tenant_erasure, gap=gap, confirm=lambda question: _confirm(args, question))
    _print(result, True)
    _print_replay_problems(result)
    return 2 if result.get("failed") or result.get("tenants_withheld") else 0


def cmd_swap_database(args: argparse.Namespace) -> int:
    target = PgTarget.from_url(_database_url(args))
    live, restored = validate_db_name(args.live), validate_db_name(args.restored)
    pre = validate_db_name(args.keep_as or f"hocx_pre_restore_{time.strftime('%Y%m%d%H%M%S')}")
    with PgTools(target) as pg:
        if not pg.database_exists(restored):
            print(f"FEHLER: {restored} existiert nicht", file=sys.stderr)
            return 1
        _confirm(args, f"{live} wird zu {pre} umbenannt und {restored} wird zu {live}. Alle Verbindungen werden beendet. Fortfahren?")
        exists = pg.database_exists(live)
        for name in ([live] if exists else []) + [restored]:
            pg.psql(f'ALTER DATABASE "{name}" WITH ALLOW_CONNECTIONS false;', database="postgres")
        pg.psql(f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN ('{live}', '{restored}') AND pid <> pg_backend_pid();",
                database="postgres")
        if exists:
            pg.psql(f'ALTER DATABASE "{live}" RENAME TO "{pre}";', database="postgres")
        pg.psql(f'ALTER DATABASE "{restored}" RENAME TO "{live}";', database="postgres")
        pg.psql(f'ALTER DATABASE "{live}" WITH ALLOW_CONNECTIONS true;', database="postgres")
        pg.psql(f'GRANT CONNECT ON DATABASE "{live}" TO hocx_app, hocx_abgabebox, hocx_photo_worker, hocx_geo, hocx_connector;', database="postgres")
    print(f"Fertig. Bisherige Datenbank: {pre if exists else '(keine)'}")
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    config = _config(args)
    if not args.i_understand_this_creates_a_new_repository:
        print("Sicherheitsabfrage: --i-understand-this-creates-a-new-repository fehlt. Ein bestehendes Repository wird nie überschrieben.",
              file=sys.stderr)
        return 1
    borg = Borg(config)
    try:
        borg.init()
        info = borg.repo_info()
    except BorgError as exc:
        print(f"FEHLER: {exc} ({exc.code})", file=sys.stderr)
        return 1
    finally:
        borg.close()
    repo_id = info["repository"]["id"]
    print(f"Repository angelegt: {config.redacted_repository()}\nRepository-ID: {repo_id}\n"
          f"-> In .env als {config._var('REPOSITORY_ID')}={repo_id} eintragen (Pinning) und sofort den Schlüssel sichern: export-key --paper")
    return 0


def cmd_export_key(args: argparse.Namespace) -> int:
    config = _config(args)
    borg = Borg(config)
    try:
        if args.paper:
            out = config.work_dir / f"borg-key-paper-{uuid.uuid4().hex}.txt"
            borg.key_export(out, paper=True)
            print(out.read_text())
            out.unlink()
        else:
            borg.key_export(Path(args.file))
            os.chmod(args.file, 0o600)
            print(f"Schlüssel exportiert nach {args.file} - offline aufbewahren, zusammen mit der Passphrase getrennt lagern.")
    finally:
        borg.close()
    return 0


def cmd_compact(args: argparse.Namespace) -> int:
    config = _config(args)
    key = Path(args.maintenance_key or (config.maintenance_ssh_key_file or ""))
    if not key.is_file():
        print("FEHLER: Wartungsschlüssel fehlt (--maintenance-key). Mit dem append-only-Backupschlüssel gibt compact nichts frei.", file=sys.stderr)
        return 1
    borg = Borg(config, ssh_key_file=key)
    try:
        archives = borg.list_archives()
        print(f"{len(archives)} Archive im Repository. Vor dem Kompaktieren prüfen, dass keine unerwarteten Löschungen erfolgt sind "
              "(Vergleich mit dem Admin-Portal / 'list').")
        _confirm(args, "Gelöschte Daten endgültig freigeben?")
        borg.compact()
    finally:
        borg.close()
    print("Kompaktierung abgeschlossen")
    return 0


def cmd_break_lock(args: argparse.Namespace) -> int:
    config = _config(args)
    _confirm(args, "Nur ausführen, wenn sicher kein Backup-Prozess mehr läuft. Lock entfernen?")
    borg = Borg(config)
    try:
        borg.break_lock()
    finally:
        borg.close()
    return 0


def _print_partial_details(backup_set) -> None:
    for warning in (backup_set.warnings or []) if backup_set else []:
        if warning.get("code") != "missing_objects":
            continue
        print(f"WARNUNG: {warning.get('count', 0)} Objekte fehlen im Wiederherstellungspunkt (Datenbank-Dump vollständig):", file=sys.stderr)
        for item in (warning.get("items") or [])[:20]:
            print(f"  {item.get('namespace', 'main')}/{item.get('key')}", file=sys.stderr)


def _protect_options(args: argparse.Namespace) -> dict[str, Any]:
    """Optionen eines geschützten Backup-Auftrags. Der Schutz läuft ab (DEL-02): ohne --protect-days
    gilt die Standardfrist des Auslösers (vor Deploy 30 Tage, sonst 90)."""
    if not args.protect:
        return {}
    options: dict[str, Any] = {"protected": True, "protected_reason": args.reason}
    if args.protect_days is not None:
        from datetime import UTC, datetime, timedelta

        options["protected_until"] = (datetime.now(UTC) + timedelta(days=args.protect_days)).isoformat()
    return options


def cmd_enqueue_backup(args: argparse.Namespace) -> int:
    """Für deploy.sh: Backup vor riskanten Migrationen. Braucht die hocX-Datenbank.

    Läuft gerade ein anderes Backup (ein offener Auftrag je Art), wird mit --wait auf dessen Ende
    gewartet und danach der eigene (geschützte) Auftrag angelegt - kein Abbruch mit Traceback."""
    from sqlalchemy import select
    from sqlalchemy.exc import IntegrityError

    from app.backup.jobs import OPEN_JOB_STATES
    from app.core.db import system_session
    from app.models import BackupJob, BackupSet

    target_id = int(getattr(args, "target", 1) or 1)
    if not 1 <= target_id <= MAX_TARGETS:  # nur die Nummer prüfen: Repository-Zugang braucht dieser Befehl nicht
        raise BackupConfigError(f"Backup-Ziel {target_id} ist ungültig (1 bis {MAX_TARGETS})")
    key = f"{args.trigger}:{args.key or uuid.uuid4().hex}"
    if target_id != 1:
        key = f"t{target_id}:{key}"
    deadline = time.monotonic() + args.timeout
    job_id = None
    announced = None
    while job_id is None:
        with system_session("cli:backup") as db:
            job = db.scalars(select(BackupJob).where(BackupJob.idempotency_key == key)).first()
            if job is None:
                job = BackupJob(kind="backup", trigger=args.trigger, idempotency_key=key, target_id=target_id,
                                options=_protect_options(args))
                db.add(job)
                try:
                    db.commit()
                except IntegrityError:
                    db.rollback()
                    job = None
            if job is not None:
                job_id = job.id
                break
            blocking = db.scalars(select(BackupJob).where(BackupJob.target_id == target_id, BackupJob.kind == "backup",
                                                          BackupJob.state.in_(OPEN_JOB_STATES))).first()
        if blocking is not None and blocking.id != announced:
            announced = blocking.id
            print(f"Es läuft bereits ein Backup ({blocking.id}, {blocking.state}) - warte auf dessen Ende", file=sys.stderr)
        if not args.wait:
            print("Kein neuer Auftrag angelegt: ein Backup ist bereits offen (mit --wait wird gewartet)", file=sys.stderr)
            return 1
        if time.monotonic() >= deadline:
            print("Zeitlimit erreicht - das laufende Backup ist noch nicht fertig, kein eigener Auftrag angelegt", file=sys.stderr)
            return 1
        time.sleep(args.poll_seconds)
    print(f"Backup-Auftrag {job_id}")
    if not args.wait:
        return 0
    while time.monotonic() < deadline:
        with system_session("cli:backup") as db:
            job = db.get(BackupJob, job_id)
            if job.state in ("completed", "partial", "failed", "cancelled", "interrupted"):
                backup_set = db.get(BackupSet, job.backup_set_id) if job.backup_set_id else None
                print(f"Ergebnis: {job.state} {backup_set.archive_name if backup_set else ''} {job.error_message or ''}".strip())
                if job.state == "partial":
                    _print_partial_details(backup_set)
                    if args.accept_partial:
                        print("Teilweise erfolgreiches Backup wird akzeptiert (--accept-partial)", file=sys.stderr)
                        return 0
                return 0 if job.state == "completed" else 1
        time.sleep(args.poll_seconds)
    print("Zeitlimit erreicht - Backup läuft weiter, Ergebnis im Admin-Portal", file=sys.stderr)
    return 1


def _aware_time(value: str):
    from datetime import datetime

    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Zeitpunkt im ISO-Format mit Zeitzone, z. B. 2027-03-02T09:00:00+01:00") from exc
    if parsed.tzinfo is None:
        raise argparse.ArgumentTypeError("Zeitpunkt braucht eine Zeitzone (z. B. +01:00 oder Z)")
    return parsed


def cmd_record_drill(args: argparse.Namespace) -> int:
    """Notfallübung festhalten (1.20, Register H-01): Beginn und Ende der Übung. Erscheint in der
    Admin-Konsole unter System › Backups («Wiederherstellungsdauer»). deploy.sh --restore-from-backup
    ruft das am Ende selbst auf (--source deploy_restore)."""
    from datetime import UTC, datetime

    from app.core.db import system_session
    from app.services import recovery_time_service

    finished = args.finished or datetime.now(UTC)
    try:
        with system_session("cli:backup") as db:
            row_id = recovery_time_service.record_drill(
                db, scenario=args.scenario, started_at=args.started, finished_at=finished, succeeded=not args.failed,
                archive_name=args.archive, app_version=os.environ.get("HOCX_VERSION") or None, recorded_by=args.by,
                source=args.source, note=args.note,
            )
    except ValueError as exc:
        print(f"Nicht erfasst: {exc}", file=sys.stderr)
        return 1
    minutes = int((finished - args.started).total_seconds() // 60)
    print(f"Notfallübung {row_id} erfasst: {args.scenario}, {minutes // 60} h {minutes % 60:02d} min")
    return 0


def _protect_days(value: str) -> int:
    days = int(value)
    if not 1 <= days <= 3650:
        raise argparse.ArgumentTypeError("1 bis 3650 Tage")
    return days


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.backup.cli", description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repository", help="Repository-URL statt der Storage-Box-Konfiguration (z. B. für eine Kopie)")
    parser.add_argument("--target", type=int, default=1,
                        help="Backup-Ziel (1 = BACKUP_*, 2..3 = BACKUP_TARGET<n>_*); Default 1")
    parser.add_argument("--json", action="store_true", help="Ausgabe als JSON")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("info").set_defaults(func=cmd_info)
    p = sub.add_parser("list")
    p.add_argument("--all", action="store_true", help="auch als ungültig markierte Punkte")
    p.add_argument("--details", action="store_true", help="Metadaten je Punkt lesen (langsamer)")
    p.add_argument("--tsv", action="store_true", help="eine Zeile je Punkt, Tab-getrennt (für Skripte)")
    p.set_defaults(func=cmd_list)
    p = sub.add_parser("show")
    p.add_argument("archive")
    p.add_argument("--schema-state", action="store_true", help="nur die Schema-Verträglichkeit ausgeben (same/upgrade/newer/unknown)")
    p.set_defaults(func=cmd_show)
    p = sub.add_parser("verify")
    p.add_argument("archive")
    p.set_defaults(func=cmd_verify)
    p = sub.add_parser("restore-full")
    p.add_argument("--archive", required=True)
    p.add_argument("--target-db", required=True, help="Name der NEUEN Datenbank (darf nicht existieren)")
    p.add_argument("--database-url", help="Server/Zugang (Superuser), Default DATABASE_URL - mit Passwort besser --database-url-file")
    p.add_argument("--database-url-file", help="Datei mit der Datenbank-URL (Passwort nicht in der Prozessliste)")
    # Nur noch S3 (das Dateisystem-Ziel ist entfallen); der Schalter bleibt für bestehende Aufrufe.
    p.add_argument("--storage", choices=("s3",), default="s3")
    p.add_argument("--generation", type=int, help="Ziel-Generation (Default: Generation des Backups + 1)")
    p.add_argument("--s3-provider", default="s3_compatible", choices=("garage_local", "aws_s3", "hetzner", "s3_compatible"))
    p.add_argument("--s3-endpoint")
    p.add_argument("--s3-region", default="us-east-1")
    p.add_argument("--s3-bucket")
    p.add_argument("--s3-abgabebox-bucket")
    p.add_argument("--s3-prefix", default="")
    p.add_argument("--s3-addressing", default="auto", choices=("auto", "path", "virtual"))
    p.add_argument("--s3-access-key-file")
    p.add_argument("--s3-secret-key-file")
    p.add_argument("--s3-insecure", action="store_true", help="TLS-Prüfung aus (nur lokales Test-S3)")
    p.add_argument("--local-s3", action="store_true",
                   help="Ziel: lokales S3 (Garage) dieser Installation - Werte aus LOCAL_S3_*, Profil «Lokales S3» wird weiterverwendet")
    p.add_argument("--profile-name")
    p.add_argument("--allow-schema-upgrade", action="store_true")
    p.add_argument("--no-owner", action="store_true", help="Besitzer/Rechte des Dumps nicht übernehmen (fremder Server ohne hocX-Rollen)")
    p.add_argument("--no-maintenance", action="store_true", help="keine Wartung in der wiederhergestellten DB aktivieren")
    p.add_argument("--resume", action="store_true", help="bereits vorhandene, passende Objekte überspringen")
    p.add_argument("--skip-erasure-replay", action="store_true",
                   help="Löschungen nach dem Sicherungspunkt NICHT erneut anwenden (nur mit --skip-erasure-reason, wird auditiert)")
    p.add_argument("--skip-erasure-reason", help="Begründung für --skip-erasure-replay")
    p.add_argument("--erasure-journal-archive", help="bestimmtes Journal-Archiv (hocx-erasure-…) statt des jüngsten")
    p.add_argument("--allow-tenant-erasure", action="store_true",
                   help="auch Journal-Einträge der Art «tenant» anwenden (löscht ganze Mandanten; IDs und Namen werden vorher angezeigt)")
    p.add_argument("--accept-journal-gap-reason",
                   help="Begründung, um trotz unlesbarem jüngstem Journal-Archiv oder einem Journal, das älter ist als der Punkt, fortzufahren")
    p.add_argument("--yes", action="store_true")
    p.set_defaults(func=cmd_restore_full)
    p = sub.add_parser("swap-database")
    p.add_argument("--live", required=True)
    p.add_argument("--restored", required=True)
    p.add_argument("--keep-as")
    p.add_argument("--database-url", help="mit Passwort besser --database-url-file")
    p.add_argument("--database-url-file", help="Datei mit der Datenbank-URL (Passwort nicht in der Prozessliste)")
    p.add_argument("--yes", action="store_true")
    p.set_defaults(func=cmd_swap_database)
    p = sub.add_parser("erasure-journal")
    p.add_argument("action", choices=("show", "apply"))
    p.add_argument("--archive", help="bestimmtes Journal-Archiv (hocx-erasure-…), Default: das jüngste")
    p.add_argument("--allow-tenant-erasure", action="store_true",
                   help="apply: auch Einträge der Art «tenant» anwenden (löscht ganze Mandanten; IDs und Namen werden vorher angezeigt)")
    p.add_argument("--accept-journal-gap-reason",
                   help="apply: Begründung, um trotz unlesbarem jüngstem Archiv oder einem Journal, das älter ist als --since, fortzufahren")
    p.add_argument("--since", help="apply: Löschungen nach diesem Zeitpunkt (ISO mit Zeitzone) bzw. nach diesem Punkt (hocx-rp-…)")
    p.add_argument("--database-url", help="apply: Zieldatenbank, Default DATABASE_URL - mit Passwort besser --database-url-file")
    p.add_argument("--database-url-file", help="Datei mit der Datenbank-URL (Passwort nicht in der Prozessliste)")
    p.add_argument("--yes", action="store_true")
    p.set_defaults(func=cmd_erasure_journal)

    p = sub.add_parser("init")
    p.add_argument("--i-understand-this-creates-a-new-repository", action="store_true")
    p.set_defaults(func=cmd_init)
    p = sub.add_parser("export-key")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--paper", action="store_true")
    group.add_argument("--file")
    p.set_defaults(func=cmd_export_key)
    p = sub.add_parser("compact")
    p.add_argument("--maintenance-key")
    p.add_argument("--yes", action="store_true")
    p.set_defaults(func=cmd_compact)
    p = sub.add_parser("break-lock")
    p.add_argument("--yes", action="store_true")
    p.set_defaults(func=cmd_break_lock)
    p = sub.add_parser("enqueue-backup")
    p.add_argument("--trigger", default="cli", choices=("cli", "pre_deploy", "manual"))
    p.add_argument("--key", help="Idempotenzschlüssel (z. B. Zielversion)")
    p.add_argument("--protect", action="store_true",
                   help="Punkt vor der Retention schützen - befristet: vor Deploy 30 Tage, sonst 90 (--protect-days)")
    p.add_argument("--protect-days", type=_protect_days, help="Dauer des Schutzes in Tagen (1-3650)")
    p.add_argument("--reason")
    p.add_argument("--wait", action="store_true")
    p.add_argument("--timeout", type=int, default=6 * 3600, help="Sekunden insgesamt (Warten auf ein laufendes Backup eingeschlossen)")
    p.add_argument("--accept-partial", action="store_true",
                   help="Teilweise erfolgreiches Backup (Datenbank vollständig, einzelne Objekte fehlen) als Erfolg werten; "
                        "die fehlenden Objekte werden ausgegeben")
    p.add_argument("--poll-seconds", type=float, default=10, help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_enqueue_backup)
    p = sub.add_parser("record-drill", help="Notfallübung festhalten (Beginn/Ende, H-01)")
    p.add_argument("--scenario", required=True, choices=("new_server", "database", "full_restore", "tenant_copy"))
    p.add_argument("--started", required=True, type=_aware_time, help="Beginn (ISO mit Zeitzone)")
    p.add_argument("--finished", type=_aware_time, help="Ende (ISO mit Zeitzone; Standard: jetzt)")
    p.add_argument("--failed", action="store_true", help="Übung ist gescheitert")
    p.add_argument("--archive", help="verwendeter Sicherungspunkt (hocx-rp-…)")
    p.add_argument("--by", help="wer geübt hat (Name/Kürzel)")
    p.add_argument("--note", help="kurze Notiz (höchstens 500 Zeichen, keine Secrets)")
    p.add_argument("--source", default="cli", choices=("cli", "deploy_restore"), help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_record_drill)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except BackupConfigError as exc:
        print(f"Konfigurationsfehler: {exc}", file=sys.stderr)
        return 1
    except BorgError as exc:
        print(f"Borg-Fehler ({exc.code}): {exc}", file=sys.stderr)
        return 1
    except (RestoreError, PgToolError) as exc:
        print(f"Fehler ({exc.code}): {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
