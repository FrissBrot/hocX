"""hitobito-Instanzen und Verbandsprofile (Plan 2026-11-29, Abschnitte 5.2 und 13.5).

Instanzen: feste Liste (Entscheid E2a) - MiData der Pfadi (``db.scout.ch``), Jubla (``db.jubla.ch``),
Cevi (``db.cevi.ch``). Weitere Hosts nur über die Betreiber-Variable ``HITOBITO_EXTRA_HOSTS``
(z. B. eine Testumgebung); Vereine können nie selbst einen Host eingeben (SSRF, Token an fremde
Server). ``SafeHttpClient`` prüft zusätzlich https:443 und öffentliche IPs.

Profile sind Daten, kein Code: welcher Gruppentyp der «Verein» ist (Schar, Abteilung, Jungschar),
welche Rollen zum Leitungsteam, zu den Kindern, zu Extern/Begleitung zählen und welche **nie** als
aktive Mitgliedschaft zählen (Austritt-Rollen ``kind=alumnus``, Ehemaligen-Gruppen, Versandadressen).
Bei der Jubla reicht ``kind`` nicht: Endet die letzte Rolle einer Person, legt hitobito eine Rolle
«Austritt» in derselben Gruppe an und ab 15 Jahren eine Mitgliedschaft im Ehemaligenverein mit
``kind=member`` (Plan 13.2). Ohne diese Regeln erkennte hocX nie einen Austritt.

Jubla ist im Wagon-Code und an den öffentlichen Metadaten geprüft (Plan 13.1/13.2); die
Rollennamen von Pfadi und Cevi sind nur an den Live-Metadaten geprüft, die Kategorien dort
stützen sich zusätzlich auf Bezeichnungen (Heuristik). Unbekannte Hosts bekommen den generischen
Rückfall: nur ``kind=member`` wählbar, nichts vorgewählt.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.core.config import settings

# Reihenfolge = Anzeige in der Auswahl. «never»-Kategorien sind nie als aktiv wählbar.
CATEGORIES = ("leaders", "children", "members", "other", "external", "escort", "passive", "alumni", "address", "never")
NEVER_CATEGORIES = frozenset({"alumni", "address", "never"})
HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")
_LEADER_WORDS = ("leitung", "leiter", "leader", "lead", "präses", "praeses", "president", "kassier", "treasurer",
                 "adressverwalt", "groupadmin", "admin", "coach", "sekretariat", "stv")


@dataclass(frozen=True)
class Profile:
    key: str
    # Gruppentypen, die als «Verein» (hitobito-Ebene) angeboten werden
    layer_types: tuple[str, ...]
    leader_types: frozenset[str] = frozenset()
    children_types: frozenset[str] = frozenset()
    children_group_types: frozenset[str] = frozenset()
    escort_types: frozenset[str] = frozenset()
    # Gruppentypen (exakt oder Suffix), deren Rollen nie zählen (Ehemalige) bzw. extern sind
    alumni_group_suffixes: tuple[str, ...] = ()
    external_group_suffixes: tuple[str, ...] = ()
    # Bezeichnungen als Rückfall für unbekannte Rollentypen (Pfadi, Cevi)
    label_heuristics: bool = True
    version: int = 1
    known: bool = True
    # nur für die Anzeige: Gruppen, die nicht vorgewählt werden
    simple_group_types: frozenset[str] = field(default_factory=frozenset)


JUBLA = Profile(
    key="jubla",
    layer_types=("Group::Flock",),
    leader_types=frozenset({
        "Group::Flock::Leader", "Group::Flock::CampLeader", "Group::Flock::GroupAdmin", "Group::Flock::Guide",
        "Group::Flock::President", "Group::Flock::Treasurer", "Group::ChildGroup::Leader", "Group::ChildGroup::GroupAdmin",
    }),
    children_types=frozenset({"Group::ChildGroup::Child"}),
    escort_types=frozenset({"Group::Flock::Coach", "Group::Flock::Advisor"}),
    alumni_group_suffixes=("AlumnusGroup",),
    simple_group_types=frozenset({"Group::SimpleGroup"}),
    label_heuristics=False,
)
PBS = Profile(
    key="pbs",
    layer_types=("Group::Abteilung",),
    children_group_types=frozenset({
        "Group::Biber", "Group::Woelfe", "Group::Pfadi", "Group::Pio", "Group::AbteilungsRover", "Group::Pta",
    }),
    alumni_group_suffixes=("Ehemalige",),
)
CEVI = Profile(
    key="cevi",
    layer_types=("Group::Jungschar", "Group::Ortsgruppe", "Group::Verein", "Group::TenSing"),
    external_group_suffixes=("Externe", "Spender"),
    alumni_group_suffixes=("Ehemalige",),
)
GENERIC = Profile(key="generic", layer_types=(), known=False)

# Host → (Instanzschlüssel, Profil). Der Schlüssel steht in Texten der Oberfläche (instances.<key>).
FIXED_INSTANCES: dict[str, tuple[str, Profile]] = {
    "db.scout.ch": ("midata", PBS),
    "db.jubla.ch": ("jubla", JUBLA),
    "db.cevi.ch": ("cevi", CEVI),
}


def extra_hosts() -> list[str]:
    hosts = []
    for raw in (settings.hitobito_extra_hosts or "").split(","):
        host = raw.strip().lower().rstrip(".")
        if host and HOST_RE.match(host) and host not in FIXED_INSTANCES and host not in hosts:
            hosts.append(host)
    return hosts


def allowed_hosts() -> list[str]:
    return [*FIXED_INSTANCES, *extra_hosts()]


def is_allowed(host: str | None) -> bool:
    return bool(host) and host in allowed_hosts()


def instance_key(host: str) -> str:
    return FIXED_INSTANCES[host][0] if host in FIXED_INSTANCES else "other"


# Anzeigename je Instanz (Nutzer-Entscheid 03.12.2026): sichtbare Texte nennen die verbundene
# Datenbank, nie «hitobito». Markennamen, in allen Sprachen gleich (Frontend:
# common.hitobitoManaged.instances.<key>).
INSTANCE_NAMES = {"midata": "MiData", "jubla": "jubla.db", "cevi": "cevi.db"}


def display_name(host: str | None, fallback: str | None = None) -> str:
    """Name der verbundenen Datenbank für Texte: MiData, jubla.db, cevi.db; sonst ``fallback``
    (Name der Verbindung) bzw. der Host."""
    key = instance_key(host or "")
    if key in INSTANCE_NAMES:
        return INSTANCE_NAMES[key]
    return (fallback or "").strip() or (host or "").strip()


def profile_for(host: str) -> Profile:
    return FIXED_INSTANCES[host][1] if host in FIXED_INSTANCES else GENERIC


# --- Rollen einordnen ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RoleType:
    type: str
    label: str
    kind: str | None
    group_type: str


def group_type_of(role_type: str) -> str:
    return role_type.rsplit("::", 1)[0] if "::" in role_type else ""


def _suffix(value: str, suffixes: tuple[str, ...]) -> bool:
    last = value.rsplit("::", 1)[-1]
    return any(last.endswith(suffix) for suffix in suffixes)


def classify(profile: Profile, role: RoleType) -> str:
    """Kategorie eines Rollentyps (siehe ``CATEGORIES``)."""
    kind = (role.kind or "").strip().lower() or None
    group_type = role.group_type or group_type_of(role.type)
    if profile.alumni_group_suffixes and _suffix(group_type, profile.alumni_group_suffixes):
        return "alumni"
    if kind == "alumnus" or role.type.endswith("::Alumnus"):
        return "alumni"
    if role.type.endswith("::DispatchAddress"):
        return "address"
    if kind == "future":
        return "never"
    if role.type in profile.escort_types:
        return "escort"
    if kind == "external" or role.type.endswith("::External") or (
        profile.external_group_suffixes and _suffix(group_type, profile.external_group_suffixes)
    ):
        return "external"
    if kind == "passive":
        return "passive"
    if not profile.known:
        return "members" if kind == "member" else "other"
    if role.type in profile.leader_types:
        return "leaders"
    if role.type in profile.children_types:
        return "children"
    words = f"{role.type.rsplit('::', 1)[-1]} {role.label}".lower()
    if profile.label_heuristics and any(word in words for word in _LEADER_WORDS):
        return "leaders"
    if group_type in profile.children_group_types:
        return "children"
    if kind is None:
        return "other"
    return "members" if profile.label_heuristics else "other"


def selectable(profile: Profile, category: str, role: RoleType) -> bool:
    if category in NEVER_CATEGORIES:
        return False
    if not profile.known:
        # Rückfall ohne Profil: nur gewöhnliche Mitgliedschaften (Plan 13.5)
        return (role.kind or "").lower() == "member"
    return True


def default_on(profile: Profile, category: str) -> bool:
    """Voreinstellung «Leitungsteam» (Entscheid E9: Kinder nur per Häkchen)."""
    return profile.known and category == "leaders"
