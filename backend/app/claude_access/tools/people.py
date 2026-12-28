"""Werkzeuge «Personen und Zugriffe» (hocX 1.19) - nur im Kanal ``assistant``, nur lesend.

- ``person_get``: Stammdaten einer Person (Mitglied ja/nein, Eintritt, Austritt, Funktionen/Gruppen aus
  Profil-Listen, Rollen nur für Verwaltende) - wer die Personenseite sieht (``participants.read``).
- ``person_access``: was eine Person in hocX sehen und bearbeiten darf, je Bereich mit Grund.
- ``access_who``: wer einen Bereich sehen bzw. bearbeiten darf.

Beide Zugriffswerkzeuge nur mit ``access.manage`` (Lesenachweis aus der vollen Rolle, mit MFA-Nachweis
der Sitzung, ``assistant_context.build_assistant_principal``) - dieselbe Berechtigung wie die Seite
«Logins & Rollen» und «Ansehen als». Der Connector bekommt keines davon: seine Allowlist schliesst
``participants.*`` und ``access.*`` aus, und er hat keine Lesenachweise.

Personen nur als Platzhalter dieser Frage (``[Person 3]``); unbekannt, fremd und nicht einsehbar geben
wortgleich dieselbe Antwort (kein Orakel). Keine Kontaktdaten, kein Geburtsdatum, keine E-Mail.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.claude_access.context import ToolContext
from app.claude_access.policy import Output
from app.claude_access.sources import people as source
from app.claude_access.tools.common import TagText, source_ref
from app.claude_access.tools.registry import tool
from app.core.permissions import P

UNKNOWN_PERSON = ("Person nicht gefunden: nur Platzhalter aus dieser Frage angeben (z. B. «[Person 3]»), nie einen Namen. "
                  "Personen, deren Zugriffe du nicht einsehen darfst, erscheinen ebenfalls nicht.")
AreaCode = Literal[source.AREA_CODES]  # type: ignore[valid-type]


def _record(ctx: ToolContext, kind: str, person_id: int | None, area: str | None) -> None:
    """Audit nach der Werkzeug-Phase (``data_service``, App-Rolle): wer hat wessen Zugriffe angesehen."""
    record = getattr(ctx, "record_access_lookup", None)
    if record is not None:
        record(kind, person_id, area)


class PersonGetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    person: TagText


@tool(
    name="person_get", group="people", channels=("assistant",), title="hocX: Person", area="people",
    permission=P.PARTICIPANTS_READ, input_model=PersonGetInput,
    description="Stammdaten einer Person: Mitglied, Eintritt, Austritt, Funktionen und Gruppen (nur lesend).",
    assistant_description=(
        "Stammdaten einer Person der Organisation: mitglied (ja/nein), eingetreten, ausgetreten (Datum), "
        "Funktionen, Gruppen, Stufen und Ämtli mit seit/bis, Rollen in hocX (nur für Verwaltende), angelegt_ueber_import "
        "(Datum, falls über einen Mitglieder-Import angelegt). Für «Wann ist "
        "[Person 3] ein-/ausgetreten?», «Ist [Person 3] noch Mitglied?», «In welcher Gruppe ist [Person 3]?» - IMMER "
        "zuerst dieses Werkzeug, Protokolle nur ergänzend. person: genau der Platzhalter aus der Frage («[Person 3]»)."
    ),
)
def person_get(db, principal: ToolContext, args: PersonGetInput) -> Output:
    person = source.resolve_person(db, principal, args.person)
    if person is None:
        return Output(data={"gefunden": False, "hinweis": UNKNOWN_PERSON}, area="people")
    who = source.label(db, principal, person.id)
    data: dict = {"gefunden": True, "person": who, **source.membership(person),
                  "funktionen": source.functions(db, principal, person),
                  "quelle": source_ref(f"Personenseite {who}", None, f"/participants/{person.public_id}")}
    if source.may_see_roles(principal):
        rights = source.rights_of(db, [person.id]).get(person.id)
        data["rollen"] = [name for _id, name, _perms in rights.roles] if rights else []
        data["konto"] = source.account(person)
    if person.import_batch_id is not None:
        # 1.20 I8: über einen Mitglieder-Import angelegt (nur Tag, keine Datei, keine Stapeldaten)
        data["angelegt_ueber_import"] = person.created_at.date().isoformat()
    if data["ausgetreten"] is None and data["mitglied"]:
        data["hinweis"] = "Kein Austrittsdatum erfasst: die Person ist Mitglied."
    return Output(data=data, area="people")


class PersonAccessInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    person: TagText
    area: AreaCode | None = None


@tool(
    name="person_access", group="access", channels=("assistant",), title="hocX: Zugriffe einer Person", area="access",
    permission=P.ACCESS_MANAGE, input_model=PersonAccessInput,
    description="Rollen einer Person und was sie je Bereich sehen und bearbeiten darf, mit Grund.",
    assistant_description=(
        "Was darf eine Person in hocX? Rollen, Konto (Login, aktiv), höchste Einstufung und je Bereich sehen/bearbeiten "
        "ja/nein mit Grund (Recht aus Rolle, Funktion nicht im Abo, Konto ohne Login). Für «Kann [Person 3] die Finanzen "
        "sehen?» -> person=«[Person 3]», area=finanzen; «Was darf [Person 3]?» -> ohne area. Bereiche: "
        + ", ".join(source.AREA_CODES) + "."
    ),
)
def person_access(db, principal: ToolContext, args: PersonAccessInput) -> Output:
    person = source.resolve_person(db, principal, args.person)
    if person is None or not source.manageable(db, principal, person.id):
        # Schutzregel 1 wie «Ansehen als»: Konten mit mehr Rechten als die fragende Person - dieselbe Antwort
        _record(principal, "person_denied", person.id if person is not None else None, args.area)
        return Output(data={"gefunden": False, "hinweis": UNKNOWN_PERSON}, area="access")
    _record(principal, "person", person.id, args.area)
    who = source.label(db, principal, person.id)
    rights = source.rights_of(db, [person.id])[person.id]
    konto = source.account(person)
    codes = [args.area] if args.area else list(source.AREA_CODES)
    areas = [source.area_entry(principal, rights, konto["kann_sich_anmelden"], code) for code in codes]
    if not args.area:
        # Ohne Bereich nur, was die Person sieht (kurz); der Rest ist «nein»
        areas = [entry for entry in areas if entry["sehen"]["erlaubt"]]
    data = {
        "gefunden": True, "person": who, "konto": konto,
        "rollen": [name for _id, name, _perms in rights.roles],
        "hoechste_einstufung": source.LEVEL_LABELS.get(rights.max_classification, "intern")
        + (" (vertrauliche Inhalte nur mit zweitem Faktor)" if rights.max_classification >= 2 else ""),
        "zweiter_faktor_eingerichtet": source.has_factor(db, person.id),
        "bereiche": areas,
        "quelle": source_ref(f"Personenseite {who}", None, f"/participants/{person.public_id}"),
    }
    if not args.area:
        data["hinweis"] = "Aufgeführt sind nur Bereiche, die die Person sehen darf."
    # Zielperson als Objekt (1.19, Review #671): Nachprüfung der Schutzregel 1 bei der Ausgabe und beim Öffnen im Verlauf
    return Output(data=data, area="access", items=[("access", person.public_id)])


class AccessWhoInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    area: AreaCode
    action: Literal["see", "edit"] = "see"


@tool(
    name="access_who", group="access", channels=("assistant",), title="hocX: Wer hat Zugriff", area="access",
    permission=P.ACCESS_MANAGE, input_model=AccessWhoInput,
    description="Wer einen Bereich sehen bzw. bearbeiten darf (Konten mit Login), mit Rolle.",
    assistant_description=(
        "Wer darf einen Bereich sehen (action=see) oder bearbeiten (action=edit)? Liste der Konten mit Rolle, "
        "zahlen.personen = Anzahl (hocX zählt). Für «Wer kann die Finanzen sehen?» -> area=finanzen; «Wer kann "
        "Protokolle bearbeiten?» -> area=protokolle, action=edit. Bereiche: " + ", ".join(source.AREA_CODES) + "."
    ),
)
def access_who(db, principal: ToolContext, args: AccessWhoInput) -> Output:
    rule = source.AREAS[args.area]
    permission = rule.see if args.action == "see" else rule.edit
    _record(principal, "who", None, args.area)
    every = source.accounts(db, principal.tenant_id)
    all_rights = source.rights_of(db, [person.id for person in every])
    rows = [person for person in every if source.manageable_rights(principal, all_rights[person.id])]
    hidden = len(every) - len(rows)
    rights = all_rights
    people = []
    shown_ids: list[int] = []
    for person in rows:
        konto = source.account(person)
        decision = source.decide(principal, rights[person.id], konto["kann_sich_anmelden"], rule, permission,
                                 write=args.action == "edit")
        if decision["erlaubt"]:
            if len(people) < source.WHO_LIMIT:
                shown_ids.append(person.id)
            people.append({"person": source.label(db, principal, person.id),
                           "rollen": [name for _id, name, perms in rights[person.id].roles if permission.value in perms],
                           **({"reichweite": decision["reichweite"]} if "reichweite" in decision else {})})
    feature = source.feature_state(principal, rule.feature)
    data = {
        "bereich": rule.label, "aktion": "sehen" if args.action == "see" else "bearbeiten", "recht": permission.value,
        "zahlen": {"personen": len(people)},
        "personen": people[:source.WHO_LIMIT],
        "quelle": source_ref("Logins und Rollen", None, "/users"),
        "nicht_einsehbar": hidden,
        "hinweis": "Nur Konten mit Login, deren Rechte du selbst hast"
        + (f"; {hidden} Konten mit weitergehenden Rechten sind nicht aufgeführt und nicht gezählt." if hidden else ".")
        + ("" if feature == "full" else f" Die Funktion «{rule.feature}» ist im Abo nicht (voll) verfügbar."),
    }
    if rule.note:
        data["bereich_hinweis"] = rule.note
    # Aufgeführte Personen als Objekte (Schutzregel 1 beim Öffnen im Verlauf erneut geprüft)
    listed = [person for person in rows if any(person.id == shown for shown in shown_ids)]
    return Output(data=data, area="access", items=[("access", person.public_id) for person in listed])
