FROM node:26-bookworm@sha256:893ea48106e988a5f91e69629d6472600daa9d0494adf7db87eb0b886ce82255 AS deps

WORKDIR /app

COPY package.json package-lock.json* ./
RUN npm ci

FROM node:26-bookworm@sha256:893ea48106e988a5f91e69629d6472600daa9d0494adf7db87eb0b886ce82255 AS build

WORKDIR /app

COPY --from=deps /app/node_modules ./node_modules
RUN mkdir -p public
COPY . .
RUN npm run build

FROM node:26-bookworm-slim@sha256:0042e17d232a87a2cd485be1da7900fca4d10a4ad11b29e9285da1d2e54798c9 AS run

WORKDIR /app
ENV NODE_ENV=production
ENV PORT=3000
ENV HOSTNAME=0.0.0.0

# Security-Audit M4/G-04: Die Laufzeit startet nur «node server.js»; npm/npx/corepack samt ihren
# eigenen Abhängigkeiten (undici, brace-expansion ...) standen im Image-Scan und fliegen raus.
# Dazu die Sicherheitsupdates der Debian-Pakete; OS_UPGRADE_STAMP setzt build-test-images.yml je
# Lauf neu, sonst käme die Schicht aus dem Build-Cache und bliebe alt.
ARG OS_UPGRADE_STAMP=local
RUN echo "OS-Updates: ${OS_UPGRADE_STAMP}" \
    && rm -rf /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/corepack \
       /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack \
    && apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get -y upgrade \
    && rm -rf /var/lib/apt/lists/*

COPY --from=build --chown=node:node /app/public ./public
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
# next-intl Namespace-Kataloge (frontend/i18n/request.ts liest sie zur Laufzeit per fs von
# <cwd>/messages) - wie public/ und .next/static oben nicht Teil des von "next build" erzeugten
# Standalone-Traces (das verfolgt nur statisch importierte/require()te Dateien), muss also
# ebenfalls von Hand kopiert werden.
COPY --from=build --chown=node:node /app/messages ./messages

USER node

EXPOSE 3000

CMD ["node", "server.js"]
