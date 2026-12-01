#!/bin/sh
# Start des Frontends im E2E-Stack (docker-compose.e2e.yml): Produktions-Build + Standalone-Server,
# wie docker-compose.yml/Dockerfile es produktiv machen. /app/.next ist frontend/.next-e2e auf dem
# Host. E2E_FRONTEND_PREBUILT=1: Build liegt schon dort (CI-Artefakt), nur starten.
set -eu
cd /app
if [ "${E2E_FRONTEND_PREBUILT:-0}" != 1 ]; then
  npm run build
fi
if [ ! -f .next/standalone/server.js ]; then
  echo "Kein Standalone-Build unter .next/standalone (frontend/.next-e2e)" >&2
  exit 1
fi
# Statische Dateien und Übersetzungen gehören nicht zum Standalone-Trace (siehe frontend/Dockerfile).
for dir in .next/standalone/public .next/standalone/.next/static .next/standalone/messages; do
  if [ -e "$dir" ]; then rm -r "$dir"; fi
done
cp -r public .next/standalone/public
cp -r .next/static .next/standalone/.next/static
cp -r messages .next/standalone/messages
cd .next/standalone
HOSTNAME=0.0.0.0 PORT=3000 exec node server.js
