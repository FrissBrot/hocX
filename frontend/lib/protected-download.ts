/**
 * Klassifizierung K8: Downloads ab «vertraulich» nur verschlüsselt. Die unverschlüsselten GET-Wege
 * antworten dann mit 409 `download_encryption_required` (Abruf per fetch) bzw. 303 auf die Seite
 * `/protected-download` (Aufruf im Browser). Diese Seite fragt das Passwort ab und lädt über den
 * POST-Weg herunter (Passwort nur im Body, nie in der URL).
 */

export const PROTECTED_DOWNLOAD_PAGE = "/protected-download";
const ENCRYPTION_REQUIRED = "download_encryption_required";

// Nur eigene POST-Wege «…/protected-download» unter /api (kein frei wählbares Ziel)
const TARGET = /^\/api\/[A-Za-z0-9/_-]+\/protected-download(\?part=(image|video|both|original|playback))?$/;

export function isProtectedTarget(target: string | null | undefined): target is string {
  return typeof target === "string" && TARGET.test(target) && !target.includes("..") && !target.includes("//");
}

/** Pfad und Body-Felder aus dem Ziel (Query-Teile wie `part` gehen in den Body). */
export function splitTarget(target: string): { path: string; extra: Record<string, string> } {
  const [path, query = ""] = target.split("?", 2);
  const extra: Record<string, string> = {};
  for (const [key, value] of new URLSearchParams(query)) extra[key] = value;
  return { path, extra };
}

/** POST-Weg zu einem bekannten GET-Downloadweg: Dokumentdateien («…/files/pdf?download=true»),
 * Dateien («/api/stored-files/<id>/content|download»), Belege («…/content?download=true»). */
export function protectedTargetFor(downloadPath: string): string {
  const path = downloadPath.split("?", 1)[0];
  const base = path.replace(/\/(content|download)$/, "");
  return `${base}/protected-download`;
}

export function protectedDownloadHref(target: string, name?: string | null): string {
  const params = new URLSearchParams({ target });
  if (name) params.set("name", name);
  return `${PROTECTED_DOWNLOAD_PAGE}?${params.toString()}`;
}

/**
 * Nach einem fehlgeschlagenen Download per fetch: verlangt der Server Verschlüsselung, auf die
 * Passwort-Seite wechseln und `true` liefern (der Aufrufer zeigt dann keinen Fehler).
 */
export async function redirectIfEncryptionRequired(response: Response): Promise<boolean> {
  if (response.status !== 409) return false;
  try {
    const data = (await response.clone().json()) as { detail?: { code?: string; protected_path?: string; name?: string | null } };
    const detail = data.detail;
    if (detail?.code !== ENCRYPTION_REQUIRED || !isProtectedTarget(detail.protected_path)) return false;
    window.location.assign(protectedDownloadHref(detail.protected_path, detail.name));
    return true;
  } catch {
    return false;
  }
}
