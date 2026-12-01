FROM python:3.15-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app
ENV HOME=/tmp
ENV XDG_CACHE_HOME=/tmp/.cache
# Einheitliches Pixel-Limit (Security-Audit M3, wie backend/app/core/image_limits.py); app/__init__.py setzt es zusätzlich
ENV OPENCV_IO_MAX_IMAGE_PIXELS=80000000

RUN useradd --create-home --uid 5002 photo-worker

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

# YuNet face detector (MIT-licensed, see opencv_zoo's models/face_detection_yunet/LICENSE) -
# baked into the image at build time rather than fetched at container start: this container
# runs read_only (see docker-compose.*.yml) and never needs outbound network access at
# runtime, only to read/write Postgres and the shared storage mount. Pinned by SHA-256 so a
# silent upstream file change can't swap in a different model without this build noticing.
ARG YUNET_MODEL_URL=https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2026may.onnx
ARG YUNET_MODEL_SHA256=ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0
# No curl in python:3.15-slim (same reasoning as backend's healthcheck comment) - urllib
# from the stdlib is enough for one pinned, hash-verified download at build time.
RUN mkdir -p /app/models && python3 -c "\
import hashlib, sys, urllib.request; \
url, expected_sha256 = sys.argv[1], sys.argv[2]; \
data = urllib.request.urlopen(url, timeout=30).read(); \
actual_sha256 = hashlib.sha256(data).hexdigest(); \
assert actual_sha256 == expected_sha256, f'YuNet model SHA-256 mismatch: expected {expected_sha256}, got {actual_sha256}'; \
open('/app/models/face_detection_yunet.onnx', 'wb').write(data)" \
    "$YUNET_MODEL_URL" "$YUNET_MODEL_SHA256"

COPY app ./app

RUN chown -R photo-worker:photo-worker /app
USER photo-worker

CMD ["python", "-m", "app.worker"]
