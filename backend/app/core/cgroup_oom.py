"""OOM-Kills je Container aus dem cgroup-v2-Zähler ``memory.events`` (``oom_kill``) - nur lesend.

Die Docker-API zeigt ``OOMKilled`` nur, wenn der Hauptprozess des Containers stirbt. Beendet der
Kernel einen Kindprozess (z. B. einen Postgres-Backend), läuft der Container weiter und Docker
meldet nichts; der Zähler im cgroup des Containers steigt aber. Der Host-cgroup-Baum ist
schreibgeschützt unter ``settings.host_cgroup_root`` eingehängt (docker-compose, kein privileged,
keine Capabilities). Fehlt der Mount oder läuft der Host mit cgroup v1, ist ``available()`` falsch
und die Auswertung entfällt still."""

from __future__ import annotations

import glob
import os

from app.core.config import settings

# systemd-Treiber (Standard) bzw. cgroupfs-Treiber; Container-ID komplett oder als Präfix
_PATTERNS = ("system.slice/docker-{id}*.scope", "docker/{id}*")


def available() -> bool:
    """cgroup v2 des Hosts ist eingehängt (nur v2 hat cgroup.controllers im Wurzelverzeichnis)."""
    return os.path.isfile(os.path.join(settings.host_cgroup_root, "cgroup.controllers"))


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
