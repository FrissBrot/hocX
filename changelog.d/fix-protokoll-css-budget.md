---
rubrik: Behoben
---
- **Protokollseite lädt weniger CSS.** Die Protokollseite lud 403 KB Stile und lag damit über der Grenze von 400 KB der Abnahme; jetzt sind es 359 KB, die Startseite mit verlinkten Protokollen 379 statt 423 KB, «Pendenzen» 256 statt 274 KB. Die Stile des mobilen Protokoll-Editors, der Block-Dialoge, der Pendenzen-Dialoge und des Pendenzen-Kalenders sowie der Pendenzen-Bussen laden erst mit der jeweiligen Ansicht. Ursache der Lücke: Next.js lädt beim Vorladen des Links «Meine Aufgaben» in der Seitenleiste das CSS seines Layouts auf jeder Seite mit; das zählte die Prüfung im Build nicht. Sie rechnet es jetzt mit, und ein neuer Browser-Test (`css-page-weight.spec.ts`) misst wie die Abnahme. Keine sichtbare Änderung.
