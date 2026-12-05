import { headers } from "next/headers";

import { securityTxt } from "@/lib/website/security-txt";

// /.well-known/security.txt (RFC 9116) auf allen Domains des Frontends, ohne Sitzungsprüfung
// (proxy.ts-Matcher nimmt genau diesen Pfad aus). Inhalt: lib/website/security-txt.ts.

export const dynamic = "force-dynamic";

export async function GET(): Promise<Response> {
  const host = (await headers()).get("host");
  return new Response(securityTxt(host), {
    headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "public, max-age=86400" },
  });
}
