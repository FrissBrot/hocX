/**
 * Hilfen für Passwort-Manager (1.15): Nach dem Festlegen oder Ändern eines Passworts soll der
 * Browser «Speichern?» anbieten.
 *
 * - Safari/iCloud und die Erweiterungen (Bitwarden, 1Password) reagieren auf ein echtes
 *   `submit`-Ereignis mit benannten Feldern und auf einen anschliessenden Adresswechsel.
 * - Chromium kennt zusätzlich die Credential Management API: `navigator.credentials.store`.
 *
 * Das Passwort wird nur an den Browser-Passwort-Speicher übergeben, nirgends sonst abgelegt
 * oder protokolliert; Fehler bleiben still (die Anmeldung hängt nicht davon ab).
 */
type PasswordCredentialCtor = new (data: { id: string; password: string; name?: string }) => Credential;

export async function offerPasswordSave(credential: { id: string; password: string; name?: string }): Promise<void> {
  try {
    const Ctor = (window as unknown as { PasswordCredential?: PasswordCredentialCtor }).PasswordCredential;
    if (!Ctor || !credential.id || !credential.password || !navigator.credentials?.store) return;
    await navigator.credentials.store(new Ctor(credential));
  } catch {
    // Browser lehnt ab oder kennt die API nicht: Speichern bleibt dem Passwort-Manager überlassen
  }
}
