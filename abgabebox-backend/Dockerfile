FROM python:3.15-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app

RUN useradd --create-home --uid 5001 abgabebox

COPY requirements.txt .
# Lockdatei mit SHA-256 je Paket (./scripts/lock-python-deps.sh, G-07). pip selbst wird danach
# entfernt: die Laufzeit braucht es nicht, und sein mitgeliefertes urllib3/msgpack/setuptools stand
# im Image-Scan (M4).
RUN pip install --no-cache-dir --require-hashes -r requirements.txt \
    && pip uninstall -y pip \
    && rm -rf /usr/local/lib/python3.15/ensurepip

# Security-Audit M4/G-04: Sicherheitsupdates der Debian-Pakete bei jedem Kandidatenbau, auch wenn
# das Basis-Image (Digest oben) sie noch nicht enthält. build-test-images.yml setzt
# OS_UPGRADE_STAMP je Lauf neu - sonst käme diese Schicht aus dem Build-Cache und bliebe alt.
ARG OS_UPGRADE_STAMP=local
RUN echo "OS-Updates: ${OS_UPGRADE_STAMP}" \
    && apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get -y upgrade \
    && rm -rf /var/lib/apt/lists/*

COPY . .

RUN mkdir -p /app/storage && chown -R abgabebox:abgabebox /app
USER abgabebox

EXPOSE 8000

# Kein Access-Log: Pfade enthalten Link-Tokens (Datenschutz-Audit PRIV-025). Keep-Alive länger
# als Traefiks Leerlauf-Frist für Upstream-Verbindungen, wie im Backend.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", "--timeout-keep-alive", "75", "--no-access-log"]
