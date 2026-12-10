"""OOM-Kills je Container aus dem cgroup-v2-Zähler ``memory.events`` (``oom_kill``) - nur lesend.

Die Docker-API zeigt ``OOMKilled`` nur, wenn der Hauptprozess des Containers stirbt. Beendet der
Kernel einen Kindprozess (z. B. einen Postgres-Backend), läuft der Container weiter und Docker
meldet nichts; der Zähler im cgroup des Containers steigt aber. Eingehängt ist nur
``/sys/fs/cgroup/system.slice`` des Hosts, schreibgeschützt unter ``settings.host_cgroup_root``
(docker-compose, kein privileged, keine Capabilities). Der cgroupfs-Pfad (``docker/<id>``) ist
nur ein Code-Rückfall für den Fall, dass die Wurzel eingehängt wird; ohne ihn bleibt die
Auswertung bei anderem Treiber aus. Fehlt der Mount oder läuft der Host mit cgroup v1, ist ``available()`` falsch
und die Auswertung entfällt still."""

from __future__ import annotations

import glob
import os

from app.core.config import settings

# systemd-Treiber (Standard) bzw. cgroupfs-Treiber; Container-ID komplett oder als Präfix
_PATTERNS = ("system.slice/docker-{id}*.scope", "docker/{id}*")


def available() -> bool:
    """cgroup v2 des Hosts ist eingehängt (nur v2 kennt cgroup.controllers). Eingehängt ist im
    Compose nur ``system.slice`` (systemd-Treiber); die Wurzel zählt für den cgroupfs-Rückfall."""
    root = settings.host_cgroup_root
    return any(os.path.isfile(os.path.join(root, *part, "cgroup.controllers")) for part in ((), ("system.slice",)))


def oom_kill_count(container_id: str) -> int | None:
    """Zähler ``oom_kill`` des Containers; None, wenn nicht lesbar oder nicht gefunden."""
    if not container_id or not available() or not container_id.isalnum():
        return None
    root = settings.host_cgroup_root
    for pattern in _PATTERNS:
        for directory in glob.glob(os.path.join(root, pattern.format(id=container_id))):
            try:
                with open(os.path.join(directory, "memory.events"), encoding="ascii") as handle:
                    for line in handle:
                        key, _, value = line.partition(" ")
                        if key == "oom_kill":
                            return int(value)
            except (OSError, ValueError):
                continue
    return None
