---
rubrik: Wichtig beim Update
---
- **Backend liest den cgroup-Baum des Hosts (Speicher-Abstürze).** Für den OOM-Zähler hängt das Backend `/sys/fs/cgroup/system.slice` des Hosts schreibgeschützt unter `/host-cgroup/system.slice` ein (kein privileged, keine Capabilities); der Mount kommt mit `deploy.sh` über die Compose-Datei, von Hand ist nichts einzurichten. Voraussetzung sind cgroup v2 und der systemd-Treiber (Debian-Standard) – vor dem Update mit `docker info | grep -i cgroup` prüfen (`Cgroup Driver: systemd`, `Cgroup Version: 2`). Ohne diese Voraussetzung zeigt die Prüfung «Überwachung einzelner Prozesse nicht verfügbar» und erkennt nur Neustarts mit `OOMKilled` (RUNBOOK Abschnitt 48).
