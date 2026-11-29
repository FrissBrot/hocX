// Volle Seitennavigation (eigene Funktion, damit Tests sie ersetzen können: window.location.assign
// lässt sich in jsdom nicht abfangen).
export function navigateTo(url: string): void {
  window.location.assign(url);
}

/**
 * Rücksprung nach Zustimmung/Ablehnung (API-Vertrag Abschnitt 3): Top-Level-Formular-POST an
 * `redirect_url` (POST /oauth/authorize/complete des Connectors) mit dem Feld `complete_token`,
 * `application/x-www-form-urlencoded`. Kein fetch (der Connector prüft sein Cookie aus
 * /oauth/authorize und antwortet mit 303 an den Client) und das Token nie in der URL. Das Ziel muss
 * vorher mit `isSafeConsentRedirect` geprüft sein; `form-action` der CSP (lib/csp.ts) erlaubt auf
 * /claude-connect nur den Connector-Host.
 */
export function postConsentCompletion(redirectUrl: string, completeToken: string): void {
  const form = document.createElement("form");
  form.method = "post";
  form.action = redirectUrl;
  form.enctype = "application/x-www-form-urlencoded";
  form.hidden = true;
  const input = document.createElement("input");
  input.type = "hidden";
  input.name = "complete_token";
  input.value = completeToken;
  form.appendChild(input);
  document.body.appendChild(form);
  form.submit();
}
