"""Registriert die Arten von «Anfrage mit Entscheid» (1.20 K12). Geladen von den Einstiegspunkten, die Anfragen
entscheiden oder benachrichtigen (App-Start, Routen, Loops des job-workers) - nie von ``approval_service`` selbst: sonst
zöge jede Glocke bzw. jeder Worker, der ``approval_service`` erreicht, die Fachmodule samt Upload-Pipeline in seinen
Import-Graphen (test_process_kind_secrets)."""
from __future__ import annotations


def register_all() -> None:
    from app.services import expense_service  # noqa: F401 - registriert «expense_claim» beim Import


register_all()
