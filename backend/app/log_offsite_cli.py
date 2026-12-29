"""Offsite-Kopie der Siegel (1.20, Register TM-06, ``services/log_offsite_service.py``).

    python -m app.log_offsite_cli public-key           # öffentlichen Schlüssel ausgeben (notieren!)
    python -m app.log_offsite_cli export               # einen Lauf sofort ausführen
    python -m app.log_offsite_cli verify --public-key <64 hex> [--table audit_log]

Läuft im ``job-worker`` (``docker compose -p hocx exec job-worker python -m app.log_offsite_cli …``).
``verify`` liest ALLE Objekte des Ziels, prüft jede Signatur mit dem angegebenen öffentlichen
Schlüssel (bewusst nicht aus der laufenden Konfiguration: der Betreiber nimmt den Wert aus seinen
eigenen Unterlagen), die Verkettung innerhalb und zwischen den Objekten (``prev_hash``) und vergleicht
jedes Siegel mit der Datenbank. Ausgabe nur Tabellen, Siegelnummern und Anzahlen.

Exit-Code: 0 = alles stimmt, 2 = Abweichung (Signatur, Kette, überschriebenes Objekt, Datenbank) - nicht
übergehen, RUNBOOK «Hash-Kette»; 4 = Zweige, Lücken oder Unterschiede nach einem Restore - von Hand
bestätigen; 1 = Ziel nicht eingerichtet oder nicht erreichbar.

Grenze: der Befehl läuft im job-worker, also mit Code und Datenbank des Servers. Er ersetzt keinen
Abgleich auf einem fremden Rechner, wenn der Server selbst übernommen ist; der notierte öffentliche
Schlüssel stellt aber sicher, dass keine mit fremdem Schlüssel signierten Objekte als gültig gelten.
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from sqlalchemy import text

from app.core.db import system_session
from app.services import log_offsite_service as offsite


def _verify_table(db, store: offsite.Target, table: str, public_keys: list[str]) -> dict[str, Any]:
    report = {"objects": 0, "seals": 0, "bad_signature": 0, "broken_link": 0, "db_mismatch": 0, "db_missing": 0,
              "branches": 0, "gaps": 0, "overwritten": 0, "versions_unknown": 0}
    seen: dict[int, set[str]] = {}
    links: list[tuple[int, str | None, str | None]] = []
    for key in store.keys(f"{offsite._prefix()}/{table}/"):
        body = store.get(key)
        report["objects"] += 1
        versions = store.versions(key)
        if versions is None:
            report["versions_unknown"] += 1
        elif versions > 1:
            report["overwritten"] += 1
            print(f"{table}: Objekt wurde überschrieben ({versions} Versionen): {key.rsplit('/', 1)[-1]}")
        try:
            envelope = json.loads(body or b"")
        except ValueError:
            envelope = None
        valid = isinstance(envelope, dict) and envelope.get("table") == table and any(
            offsite.verify_envelope(envelope, public) for public in public_keys)
        if not valid:
            report["bad_signature"] += 1
            print(f"{table}: Signatur ungültig oder fremdes Objekt: {key.rsplit('/', 1)[-1]}")
            continue
        previous = None
        for seal in envelope.get("seals") or []:
            seq = int(seal["seq"])
            report["seals"] += 1
            if previous is not None and seal.get("prev_hash") != previous:
                report["broken_link"] += 1
                print(f"{table}: Verkettung unterbrochen bei Siegel {seq}")
            seen.setdefault(seq, set()).add(str(seal.get("seal_hash")))
            links.append((seq, seal.get("prev_hash"), seal.get("kind")))
            previous = seal.get("seal_hash")
    # Zweige (mehrere Hashes je Siegelnummer, z. B. nach einem Restore) und Lücken sind nie still ok
    report["branches"] = sum(1 for hashes in seen.values() if len(hashes) > 1)
    if seen:
        first, last = min(seen), max(seen)
        report["gaps"] = sum(1 for seq in range(first, last + 1) if seq not in seen)
    for seq, prev_hash, kind in links:
        if seq - 1 in seen and kind != "restore" and prev_hash not in seen[seq - 1]:
            report["broken_link"] += 1
            print(f"{table}: Siegel {seq} passt auf kein kopiertes Siegel {seq - 1}")
    rows = dict(db.execute(text("SELECT seq, seal_hash FROM log_seal WHERE table_name = :t"), {"t": table}).all())
    for seq, hashes in seen.items():
        actual = rows.get(seq)
        if actual is None:
            report["db_missing"] += 1
        elif actual not in hashes:
            report["db_mismatch"] += 1
    return report


def cmd_verify(public_keys: list[str], tables: list[str]) -> int:
    """Exit 0 = stimmt, 2 = Abweichung, 4 = Zweig, Lücke oder abweichende Datenbank nach einem Restore -
    von Hand bestätigen (ein Restore erklärt Zweige; sonst wie eine Abweichung behandeln)."""
    store = offsite.target()
    keys = [value.strip().lower() for value in public_keys]
    problems = notices = 0
    with system_session("job:log_offsite_verify") as db:
        for table in tables:
            report = _verify_table(db, store, table, keys)
            restored = bool(db.scalar(text("SELECT EXISTS (SELECT 1 FROM log_seal WHERE table_name = :t AND kind = 'restore')"), {"t": table}))
            print(
                f"{table}: Objekte {report['objects']}, Siegel {report['seals']}, Signatur ungültig {report['bad_signature']}, "
                f"Kette unterbrochen {report['broken_link']}, abweichend in der Datenbank {report['db_mismatch']}, "
                f"fehlt in der Datenbank {report['db_missing']}, Zweige {report['branches']}, Lücken {report['gaps']}, "
                f"überschrieben {report['overwritten']}, Versionen nicht prüfbar {report['versions_unknown']}"
            )
            hard = report["bad_signature"] + report["broken_link"] + report["overwritten"]
            db_diff = report["db_mismatch"] + report["db_missing"]
            soft = report["branches"] + report["gaps"]
            if restored:
                soft += db_diff
            else:
                hard += db_diff
            problems += hard
            notices += soft
    if problems:
        print("ABWEICHUNG - nicht übergehen (RUNBOOK «Hash-Kette», Abschnitt Offsite-Kopie).", file=sys.stderr)
        return 2
    if notices:
        print("Zweige, Lücken oder Unterschiede nach einem Restore - von Hand bestätigen (RUNBOOK «Hash-Kette»).", file=sys.stderr)
        return 4
    print("Offsite-Kopie stimmt mit Signatur, Verkettung und Datenbank überein.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.log_offsite_cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("public-key", help="öffentlichen Signaturschlüssel ausgeben")
    sub.add_parser("export", help="Siegel sofort kopieren (wie ein Lauf des Jobs)")
    verify = sub.add_parser("verify", help="alle Objekte im Ziel prüfen und mit der Datenbank vergleichen")
    verify.add_argument("--public-key", required=True, action="append",
                        help="öffentlicher Schlüssel aus den eigenen Unterlagen (64 Hex); mehrfach für frühere Schlüssel")
    verify.add_argument("--table", choices=offsite.TABLES, action="append")
    args = parser.parse_args(argv)
    try:
        if args.command == "public-key":
            public = offsite.public_key_hex()
            print(f"{public}  (key_id {offsite.key_id_for(bytes.fromhex(public))})")
            return 0
        if not offsite.configured():
            print("Kein Offsite-Ziel eingerichtet (LOG_OFFSITE_* in .env, RUNBOOK «Hash-Kette»).", file=sys.stderr)
            return 1
        if args.command == "export":
            with system_session("job:log_offsite_export") as db:
                result = offsite.run_tick(db)
            print(f"kopiert: {result.get('exported')}, abgeglichen: {result.get('compared') or '-'}")
            return 0
        if args.command == "verify":
            return cmd_verify(args.public_key, args.table or list(offsite.TABLES))
    except offsite.OffsiteError as exc:
        print(f"Fehler: {exc.code}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
