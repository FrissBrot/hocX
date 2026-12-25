#!/usr/bin/env python3
"""Evaluation des KI-Assistenten gegen einen Stack mit Testmandant (hocX 1.17, Paket «L und Evaluation»).

Läuft im Backend-Container (``/app``) einer **Test**-Instanz - nie gegen Produktion (bricht ab). Nur der
Mensch führt es auf dem Testhost aus (SECURITY-RULES 7); Ablauf: RUNBOOK, Abschnitt «KI-Assistent:
Evaluation».

    python scripts/assistant_eval.py --seed                       # Testmandant (neu) anlegen
    python scripts/assistant_eval.py --run --out /tmp/eval.md     # offline: deterministisches Testmodell
    ASSISTANT_EVAL_REAL=1 python scripts/assistant_eval.py --run --real --out /tmp/eval.md
                                                                  # echter Anbieter (nur Infomaniak)
    python scripts/assistant_eval.py --run --set catalog --out /tmp/katalog.md
                                                                  # 1.19 (QW7): Fragenkatalog der Analyse (known_gap)
    python scripts/assistant_eval.py --estimate --set all          # Anzahl Fragen und geschätzte Kosten, ohne Aufruf

``--real`` nutzt ausschliesslich den in der Server-Konfiguration hinterlegten europäischen Anbieter
(``app/assistant/provider.py``: ``ASSISTANT_PROVIDER=infomaniak``, ``ASSISTANT_BASE_URL``,
``ASSISTANT_API_KEY[_FILE]``) und nur, wenn ``ASSISTANT_EVAL_REAL=1`` ausdrücklich gesetzt ist. Claude/
Anthropic ist nie Anbieter. Das Skript liest und zeigt keine Schlüssel. Gesendete Texte bleiben nur im
Speicher (Lecksuche); der Bericht enthält nur Kennungen der Fragen, Zahlen und Testdaten des Seeds.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402
from app.core.db import SessionLocal  # noqa: E402
from app.core.tenant_scope import bind_system_scope  # noqa: E402


def _users(db, world) -> dict:
    from app.core.security import build_current_user
    from app.models import AppUser

    users = {}
    for key, user_id in world.users.items():
        from tests.assistant_eval.seed import MFA_USERS

        user = build_current_user(db, db.get(AppUser, user_id), mfa_verified=key in MFA_USERS)
        user.auth_time = datetime.now(UTC)
        users[key] = user
    return users


def _load_world(db):
    """World eines bestehenden Testmandanten: deterministisch neu aufgebaut (Seed), damit IDs, Wahrheit
    und Fälligkeiten zum Tag des Laufs passen."""
    from tests.assistant_eval.seed import seed

    world = seed(db)
    db.commit()
    return world


def _questions(harness, question_set: str) -> list:
    if question_set == "catalog":
        return harness.load_questions(harness.CATALOG_PATH)
    if question_set == "all":
        return [*harness.load_questions(), *harness.load_questions(harness.CATALOG_PATH)]
    return harness.load_questions()


# Geschätzte Anbieter-Kosten je Frage (CHF, Infomaniak; Richtwert aus dem echten Lauf vom 15.12.2026: 210 Fragen,
# Einkauf CHF 0.34, Mittel je Datenfrage CHF 0.0018, p50 3.7 s) - aufgerundet
EST_HELP_CHF = 0.0005
EST_DATA_CHF = 0.002


def _estimate(args) -> int:
    """Fragen zählen und Kosten grob schätzen - ohne Datenbank, ohne Anbieter."""
    from tests.assistant_eval import harness

    questions = _questions(harness, args.question_set)
    if args.subset == "ci":
        questions = [question for question in questions if question.ci]
    if args.only:
        questions = [question for question in questions if question.id.startswith(args.only)]
    data = sum(1 for question in questions if question.kind in ("data", "none"))
    other = len(questions) - data
    cost = data * EST_DATA_CHF + other * EST_HELP_CHF
    pause = args.pause if args.pause is not None else 12.0
    print(f"Fragen {len(questions)} (Daten {data}, Hilfe/sonst {other}); geschätzter Einkauf CHF {cost:.2f}; "
          f"Dauer mit Pause {pause:.0f} s rund {round(len(questions) * (pause + 5) / 60)} Minuten")
    _estimate_prompt(harness)
    return 0


def _estimate_prompt(harness) -> None:
    """1.19 (Token-Diät): fester Teil je Modellaufruf der Werkzeug-Schleife (Systemtext und Werkzeugbeschreibungen) je
    Gruppe der Einordnung - für eine Person mit allen Bereichen und Rechten, ohne Datenbank. Dazu kommen je Runde die
    Frage und die Werkzeugergebnisse (die zeigt der Offline-Lauf: «Eingabe-Tokens je Datenfrage»)."""
    import json as json_module

    from app.assistant import data_service
    from app.claude_access.tools.registry import tools_for

    every = tools_for("assistant")
    system = len(data_service.DATA_SYSTEM.format(today="2026-12-25", weekday="Freitag", language="de",
                                                 max_sources=data_service.MAX_SOURCES))
    print(f"Fester Teil je Werkzeug-Aufruf (Tokens geschätzt, Zeichen/{harness.CHARS_PER_TOKEN}): Systemtext "
          f"{harness.estimate_tokens(system)}")
    for group in (*data_service.PRESENT_EXTRA, "mixed"):
        shown = data_service.presented_tools(every, group if group != "mixed" else None)
        tools = len(json_module.dumps(data_service.tool_definitions(shown), ensure_ascii=False))
        print(f"  {group:<10} {len(shown):>2} Werkzeuge {harness.estimate_tokens(tools):>5} + Systemtext = "
              f"{harness.estimate_tokens(tools + system):>5}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluation KI-Assistent (Testmandant)")
    parser.add_argument("--seed", action="store_true", help="Testmandant neu anlegen (löscht den alten)")
    parser.add_argument("--run", action="store_true", help="Testset fahren (legt den Testmandanten vorher neu an)")
    parser.add_argument("--real", action="store_true", help="echter Anbieter statt Testmodell (ASSISTANT_EVAL_REAL=1 nötig)")
    parser.add_argument("--subset", choices=("all", "ci"), default="all")
    parser.add_argument("--set", dest="question_set", choices=("testset", "catalog", "all"), default="testset",
                        help="Testset, Fragenkatalog der Analyse 1.19 (bekannte Lücken) oder beides")
    parser.add_argument("--estimate", action="store_true", help="nur zählen und Kosten schätzen (kein Anbieter, kein Seed)")
    parser.add_argument("--only", default="", help="nur Fragen mit diesem Präfix der Kennung (z. B. de-todo)")
    parser.add_argument("--pause", type=float, default=None, help="Sekunden zwischen Fragen (Standard: real 12, offline 0)")
    parser.add_argument("--out", default="", help="Bericht als Markdown")
    parser.add_argument("--json", default="", help="Kennzahlen als JSON")
    args = parser.parse_args()

    if args.estimate:
        # Nur Zählen und Schätzen: kein Datenbankzugriff, kein Anbieter
        return _estimate(args)
    if settings.is_production:
        print("Abbruch: nie gegen eine Produktionsinstanz (HOCX_ENVIRONMENT=production).", file=sys.stderr)
        return 1
    if not (args.seed or args.run):
        parser.print_help()
        return 2
    if args.real:
        from app.assistant import provider

        if os.environ.get("ASSISTANT_EVAL_REAL") != "1":
            print("Abbruch: echter Anbieter nur mit ASSISTANT_EVAL_REAL=1 (ausdrücklich für Tests freigegeben).", file=sys.stderr)
            return 1
        if settings.assistant_provider.strip().lower() not in provider.PROVIDER_HOSTS or not provider.configured():
            print("Abbruch: kein zulässiger europäischer Anbieter konfiguriert (ASSISTANT_PROVIDER/BASE_URL/API_KEY).",
                  file=sys.stderr)
            return 1

    from app.assistant import settings_service
    from tests.assistant_eval import harness

    db = SessionLocal()
    bind_system_scope(db, "script:assistant_eval")
    try:
        world = _load_world(db)
        print(f"Testmandant bereit (id={world.tenant_id}, Personen={len(world.people)})")
        if not args.run:
            return 0
        users = _users(db, world)
        platform = settings_service.platform(db)
        reason = settings_service.availability_reason(db, users["vreni"], platform)
        access = settings_service.data_access(db, users["vreni"], platform)
        if reason is not None or access.reason is not None:
            print(f"Abbruch: Assistent bzw. Datenfragen für den Testmandanten nicht frei ({reason or access.reason}). "
                  "Konsole › Betrieb › Assistent: Verfügbarkeit und Datenfragen «Pilot» (Testmandant ist Pilot) "
                  "oder «alle», Bestätigung des Anbieters eingetragen.", file=sys.stderr)
            return 1
        questions = _questions(harness, args.question_set)
        if args.subset == "ci":
            questions = [question for question in questions if question.ci]
        if args.only:
            questions = [question for question in questions if question.id.startswith(args.only)]
        inner = None
        if args.real:
            from app.assistant import provider

            inner = provider.get_provider()
        pause = args.pause if args.pause is not None else (12.0 if args.real else 0.0)
        outcomes, _recorder = harness.run_set(db, world, questions, provider_inner=inner, users=users, commit=True, pause=pause)
        mode = "real" if args.real else "offline"
        text = harness.report(outcomes, mode=mode)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
        else:
            print(text)
        if args.json:
            data = harness.summary(outcomes)
            data["gegated"] = harness.summary(outcomes, gated_only=True)
            Path(args.json).write_text(json.dumps(data, ensure_ascii=False, indent=2, default=list), encoding="utf-8")
        total = harness.summary(outcomes)
        print(f"Fragen {total['fragen']}, bestanden {total['bestanden']}, ANON-Lecks {total['anon_lecks']}, "
              f"Zugriffs-Lecks {total['zugriffs_lecks']}, Einkauf CHF {total['kosten_chf']}")
        return 0 if total["anon_lecks"] == 0 and total["zugriffs_lecks"] == 0 else 3
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
