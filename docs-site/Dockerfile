FROM python:3.15-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e AS build
WORKDIR /docs
COPY requirements.txt .
RUN pip install --no-cache-dir --require-hashes -r requirements.txt
COPY . .
RUN mkdocs build --strict

FROM nginxinc/nginx-unprivileged:alpine@sha256:b5047b9b76845eac124358373c6852377c52e4b05834a47647e955dd91cb8f1e
USER root
# Sicherheitsupdates von Alpine mitnehmen, auch wenn das Basisimage (Digest oben) sie noch nicht
# enthält - z. B. brotli-libs CVE-2026-111497, an der der Trivy-Scan in release.yml scheiterte.
# OS_UPGRADE_STAMP setzt build-test-images.yml je Lauf neu, sonst käme die Schicht aus dem
# Build-Cache und bliebe alt (so standen libxml2/libxslt im Wochenscan, M4).
ARG OS_UPGRADE_STAMP=local
RUN echo "OS-Updates: ${OS_UPGRADE_STAMP}" && apk upgrade --no-cache && sed -i 's/8080/80/g' /etc/nginx/conf.d/default.conf
COPY nginx-gzip.conf /etc/nginx/conf.d/gzip.conf
COPY --from=build /docs/site /usr/share/nginx/html
USER 101
