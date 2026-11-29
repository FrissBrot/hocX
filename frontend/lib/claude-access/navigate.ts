// Volle Seitennavigation (eigene Funktion, damit Tests sie ersetzen können: window.location.assign
// lässt sich in jsdom nicht abfangen).
export function navigateTo(url: string): void {
  window.location.assign(url);
}
