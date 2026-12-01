FROM python:3.14-slim@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app
ENV HOME=/tmp
ENV XDG_CACHE_HOME=/tmp/.cache

# PDFs erzeugt die Dokument-Engine mit Typst (Python-Paket, Schriften im Repo) - keine
# Systempakete dafür nötig.
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Backup-Worker (app/workers/backup_worker.py, Recovery-CLI app/backup/cli.py): BorgBackup 1.4
# aus Debian (signiert), SSH-Client für die Hetzner Storage Box und der PostgreSQL-Client in der
# Hauptversion des Servers (pg_dump/pg_restore müssen dazu passen - aus dem offiziellen
# PGDG-Repository, Debian liefert nur die neueste Version). Siehe docs-site/docs/technik/backup/.
ARG PG_MAJOR=18
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-common ca-certificates \
    && /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y \
    && apt-get install -y --no-install-recommends \
       "borgbackup=1.4.*" \
       openssh-client \
       "postgresql-client-${PG_MAJOR}" \
    && borg --version | grep -q "^borg 1\.4\." \
    && rm -rf /var/lib/apt/lists/*
ENV PATH="/usr/lib/postgresql/${PG_MAJOR}/bin:${PATH}"

# Dokumentverarbeitung (document-worker, app/services/documents/): LibreOffice ohne GUI für die
# PDF-Konvertierung, Tesseract + Poppler für den OCR-Fallback, metrisch kompatible Schriften für
# Office-Dokumente. Eigene Schicht, damit die Schichten davor im Cache bleiben. Nur der
# document-worker ruft diese Programme auf - nie der Webprozess.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libreoffice-writer-nogui \
    libreoffice-calc-nogui \
    libreoffice-impress-nogui \
    tesseract-ocr \
    tesseract-ocr-deu \
    tesseract-ocr-fra \
    tesseract-ocr-ita \
    poppler-utils \
    fonts-liberation \
    fonts-dejavu-core \
    fonts-crosextra-carlito \
    fonts-crosextra-caladea \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --gid 5001 hocx-storage \
    && useradd --create-home --uid 5000 --gid 5001 hocx \
    && install -d -m 2770 -o hocx -g hocx-storage /var/lib/hocx/geoip
# /var/lib/hocx/geoip: Mountpunkt des Volumes geoip_data (DB-IP-Länderdatenbank, app/core/geoip.py).
# Docker übernimmt Besitzer und Rechte dieses Verzeichnisses beim ersten Anlegen des Volumes - so
# kann der job-worker (uid 5000) dort schreiben, ohne dass deploy.sh Rechte setzen muss.

COPY requirements.txt .
# Lockdatei mit SHA-256 je Paket (./scripts/lock-python-deps.sh, G-07). pip selbst wird danach
# entfernt: die Laufzeit braucht es nicht, und sein mitgeliefertes urllib3/msgpack/setuptools stand
# im Image-Scan (M4).
RUN pip install --no-cache-dir --require-hashes -r requirements.txt \
    && pip uninstall -y pip \
    && rm -rf /usr/local/lib/python3.14/ensurepip

# Security-Audit M4/G-04: Sicherheitsupdates der Debian-Pakete bei jedem Kandidatenbau, auch wenn
# das Basis-Image (Digest oben) sie noch nicht enthält. build-test-images.yml setzt
# OS_UPGRADE_STAMP je Lauf neu - sonst käme diese Schicht aus dem Build-Cache und bliebe alt.
ARG OS_UPGRADE_STAMP=local
RUN echo "OS-Updates: ${OS_UPGRADE_STAMP}" \
    && apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get -y upgrade \
    && rm -rf /var/lib/apt/lists/*

COPY . .

RUN chown -R hocx:hocx-storage /app

USER hocx

EXPOSE 8000

# Kein Access-Log: Pfade enthalten Freigabe-, Kalender- und Abgabebox-Tokens (Datenschutz-Audit PRIV-025).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", "--timeout-keep-alive", "75", "--ws-max-size", "65536", "--no-access-log"]
