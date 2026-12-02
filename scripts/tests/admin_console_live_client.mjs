// Echte Admin-Anmeldung über Traefiks Admin-Entrypoint (1.10.2), aufgerufen von scripts/e2e.sh admin-live.
//
// Wie ein Browser hinter dem OpenZiti-Tunnel: TLS mit SNI und Host der Admin-Domain, Origin
// https://<admin-domain>. Ablauf: Passwort + Passkey (Software-Passkey aus frontend/e2e, Einrichtung
// beim ersten Login), dann eine Konsolen-Seite. Die Seite rendert das Admin-Frontend serverseitig und
// prüft die Sitzung dabei selbst direkt beim Backend (Gate-Header + X-Forwarded-Host) - genau der
// Weg, der in 1.10.0 nach dem Update an TRUSTED_PROXY_HOSTS=traefik scheiterte.
//
// Umgebung: ADMIN_LIVE_DOMAIN, ADMIN_LIVE_PORT, ADMIN_LIVE_CA (PEM), ADMIN_LIVE_EMAIL, ADMIN_LIVE_PASSWORD.
// Node >= 23.6 (lädt soft-passkey.ts ohne Build).
import fs from "node:fs";
import https from "node:https";

import { SoftPasskey } from "../../frontend/e2e/soft-passkey.ts";

const domain = process.env.ADMIN_LIVE_DOMAIN;
const port = Number(process.env.ADMIN_LIVE_PORT);
const ca = fs.readFileSync(process.env.ADMIN_LIVE_CA);
const origin = `https://${domain}`;
const cookies = new Map();

function request(method, path, body) {
  const payload = body === undefined ? null : Buffer.from(JSON.stringify(body));
  // Host ohne Port wie hinter dem OpenZiti-Tunnel (Browser auf 443); der Origin-Schutz vergleicht ihn
  // mit dem Origin https://<admin-domain>
  const headers = { Host: domain, Origin: origin, Accept: "application/json, text/html" };
  if (payload) {
    headers["Content-Type"] = "application/json";
    headers["Content-Length"] = String(payload.length);
  }
  if (cookies.size > 0) headers.Cookie = [...cookies].map(([name, value]) => `${name}=${value}`).join("; ");
  return new Promise((resolve, reject) => {
    const req = https.request({ host: "127.0.0.1", port, servername: domain, ca, method, path, headers, timeout: 60_000 }, (res) => {
      const chunks = [];
      res.on("data", (chunk) => chunks.push(chunk));
      res.on("end", () => {
        for (const line of res.headers["set-cookie"] ?? []) {
          const [pair] = line.split(";");
          const index = pair.indexOf("=");
          const name = pair.slice(0, index).trim();
          const value = pair.slice(index + 1).trim();
          if (value === "" || /max-age=0/i.test(line)) cookies.delete(name);
          else cookies.set(name, value);
        }
        resolve({ status: res.statusCode, headers: res.headers, text: Buffer.concat(chunks).toString("utf8") });
      });
    });
    req.on("timeout", () => req.destroy(new Error(`${method} ${path}: Zeitüberschreitung`)));
    req.on("error", reject);
    if (payload) req.write(payload);
    req.end();
  });
}

function fail(message, response) {
  const detail = response ? ` (HTTP ${response.status}: ${response.text.slice(0, 300).replace(/\s+/g, " ")})` : "";
  console.error(`FEHLER: ${message}${detail}`);
  process.exit(1);
}

async function json(method, path, body) {
  const response = await request(method, path, body);
  if (response.status < 200 || response.status >= 300) fail(`${method} ${path}`, response);
  return JSON.parse(response.text);
}

const login = await json("POST", "/api/admin/auth/login", {
  email: process.env.ADMIN_LIVE_EMAIL,
  password: process.env.ADMIN_LIVE_PASSWORD,
});
if (login.mfa?.status !== "setup_required") fail(`unerwarteter Anmeldestatus ${JSON.stringify(login.mfa ?? null)} (frischer Stack erwartet)`);
const passkey = SoftPasskey.create();
const start = await json("POST", "/api/admin/auth/mfa/passkey/setup/start", { ticket: login.mfa.ticket });
await json("POST", "/api/admin/auth/mfa/passkey/setup/complete", {
  flow_token: start.flow_token,
  label: "admin-live",
  credential: passkey.registration(start.public_key, origin),
});
console.log("    Admin-Anmeldung (Passwort + Passkey) über Traefik: ok");

const session = await json("GET", "/api/admin/auth/session");
if (session.authenticated !== true) fail(`Sitzung über Traefik nicht angemeldet: ${JSON.stringify(session)}`);

// Konsolen-Seiten: serverseitig gerendert, Sitzungsprüfung vom Admin-Frontend direkt beim Backend
for (const path of ["/admin", "/admin/tenants"]) {
  const page = await request("GET", path);
  if (page.status !== 200) fail(`Konsolen-Seite ${path}`, page);
  if (!page.text.includes("admin-frame") || page.text.includes("login-frame")) {
    fail(`Konsolen-Seite ${path} zeigt nicht die Konsole (Fehlerseite «Verbindung unterbrochen»/«Admin-Sitzung konnte nicht geprüft werden»?)`, page);
  }
  console.log(`    Konsolen-Seite ${path} mit Admin-Sitzung: ok`);
}
