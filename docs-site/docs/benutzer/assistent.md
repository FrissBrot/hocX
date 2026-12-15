# KI-Assistent

Der Assistent hilft bei der Bedienung von hocX: Er beantwortet Fragen wie «Wie lege ich eine
Pendenz an?», zeigt den Weg zur passenden Seite und erklärt, warum du etwas nicht siehst. Er kennt
die hocX-Hilfe (diese Benutzerdoku), aber **keine Inhalte eurer Organisation** – keine Pendenzen,
Protokolle, Personen oder Dateien. Fragen zu euren Inhalten beantwortet er noch nicht; er nennt dann
die Seite, auf der du sie findest.

Der Assistent ist standardmässig aus. Er erscheint erst, wenn hocX ihn freigegeben hat, er im Abo
eurer Organisation enthalten ist und eure Organisation ihn eingeschaltet hat.

## Fragen stellen {#fragen}

- Öffne den Assistenten mit **Assistent** oben in der Kopfzeile oder mit dem Tastenkürzel, das die
  Tastenhilfe («?») unter «Assistent öffnen oder schliessen» anzeigt.
- In der Suche (Strg+K, Mac ⌘K) steht nach dem Tippen zuunterst der Eintrag **Assistent fragen: …**.
  Er übergibt den getippten Text an den Assistenten. Die normale Suche bleibt unverändert; der
  Assistent wird nie von selbst gefragt.
- Enter sendet die Frage, Umschalt+Enter macht eine neue Zeile. Mit **Abbrechen** brichst du eine
  laufende Frage ab.
- Die Antwort nennt ihre **Quellen** (Seiten dieser Hilfe). Antworten können Fehler enthalten;
  prüfe im Zweifel die Quelle.
- Unter jeder Antwort kannst du **Hilfreich** oder **Nicht hilfreich** wählen. Gespeichert wird nur
  die Bewertung, nie die Frage oder die Antwort.

Die Unterhaltung wird nicht gespeichert und endet beim Neuladen der Seite.

## Hierhin {#hierhin}

Passt eine Seite oder ein Knopf zur Frage, zeigt der Assistent **Hierhin: …**. Ein Klick öffnet die
Seite; ist es ein Knopf, wird er hervorgehoben und mit einem kurzen Hinweis erklärt. **Fertig**
oder Escape schliesst den Hinweis. Der Assistent klickt nie selbst und ändert nichts.

## Warum sehe ich etwas nicht? {#berechtigungen}

Fehlt dir für eine Seite ein Recht oder ist eine Funktion nicht im Abo, zeigt der Assistent die
Karte **Darum siehst du das nicht**: welches Recht bzw. welche Funktion fehlt und **wer helfen
kann** (Admins eurer Organisation). Rechte vergibt ein Admin unter *Einstellungen › Zugriff*
(siehe [Rollen und Rechte](rollen.md)).

## Was der Assistent beantwortet {#themen}

- Bedienung von hocX und die Arbeit der Organisation mit hocX (z. B. wie eine Sitzung mit Protokoll abläuft).
- Keine Rechts-, Steuer- oder Statutenberatung, keine allgemeinen Wissensfragen, keine Texte. Solche
  Fragen lehnt er mit einem festen Hinweis ab.
- Findet er in der Hilfe nichts Passendes, sagt er das, statt zu raten.

## Einschalten für die Organisation {#einschalten}

Unter *Einstellungen › Assistent* (Recht «Einstellungen verwalten») schaltest du den Assistenten für
die Organisation ein oder aus. Beim Einschalten bestätigst du, dass Fragen an einen externen
KI-Anbieter gehen; hocX verlangt dafür eine frische Anmeldung.

Wer fragen darf, regelt das Recht **Assistent nutzen** in den Rollen. Beim Update erhalten alle
Rollen dieses Recht; ein Admin kann es einer Rolle unter *Einstellungen › Zugriff* entziehen.

## Kontingent {#kontingent}

Jede Organisation hat je Kalendermonat ein Kontingent an **Fragen**; wie viele, legt das Abo fest.
Eine Hilfe-Frage zählt wie 1 Frage, eine Frage zu euren Daten wie 5 Fragen, eine gründliche
Auswertung wie 25 Fragen. Gezählt wird nur eine Antwort mit Quelle: «Dazu finde ich in der
hocX-Hilfe nichts», Absagen, Grüsse und Fehler zählen nicht. Am Monatsanfang beginnt das
Kontingent neu, Reste werden nicht übertragen.

Unter *Einstellungen › Assistent* sehen Personen mit dem Recht «Einstellungen verwalten»
**Verbrauch im** laufenden Monat: «x von y Fragen diesen Monat», die Aufteilung nach Hilfe, Daten
und Gründlich und die **Letzten Monate**. Gezählt wird je Organisation, nicht je Person.

Ist das Kontingent aufgebraucht (oder enthält das Abo keines):

- Fragen zu euren Daten sind bis zum Monatswechsel pausiert. Es entstehen keine Mehrkosten.
- Hilfe-Fragen zur Bedienung gehen weiter, aber nur bis zu einem Tageslimit je Person. Danach
  meldet der Assistent, dass es morgen wieder geht.
- Reicht das Kontingent nicht für eine gründliche Auswertung, bleibt die Antwort auf der
  Standardstufe; der Assistent sagt das in der Antwort.

Jede gestellte Hilfe-Frage ohne Kontingent zählt zum Tageslimit, auch wenn sie mehrfach gleichzeitig
abgeschickt wird.

### Monatsgrenze {#monatsgrenze}

Zusätzlich zum Kontingent hat jede Organisation eine Monatsgrenze, die hocX intern festlegt (je Abo,
bei Bedarf für eure Organisation angepasst). Auch Hilfe-Fragen ohne Kontingent zählen dazu. Ist sie
erreicht, pausiert der Assistent **nur für eure Organisation** bis Ende Monat; unter
*Einstellungen › Assistent* steht dann: «Die Monatsgrenze eurer Organisation ist erreicht. Der
Assistent pausiert für euch bis Ende Monat, andere Organisationen sind nicht betroffen.»

## Datenschutz {#datenschutz}

- An den Anbieter gehen nur die Frage (pseudonymisiert, siehe unten), der Bereich der Seite (z. B.
  «Pendenzen»), die Sprache und Auszüge aus dieser Hilfe. Keine Namen, keine Inhalte eurer
  Organisation, keine Kennung von Person oder Organisation.
- **Pseudonymisierung (immer an):** Bevor etwas an den Anbieter geht, ersetzt hocX Namen von Personen
  (auch erfasste Übernamen), den Namen eurer Organisation und von Partnerorganisationen, E-Mail-Adressen,
  Telefonnummern, Adressen mit PLZ/Ort, Geldbeträge und Kennnummern (IBAN/Konto, Mitglieder- und
  AHV-Nummer) durch Platzhalter wie «[Person 1]» oder «[Betrag 1]». In der Antwort setzt hocX die echten
  Angaben wieder ein - der Anbieter sieht sie nie. Das gilt für eure Frage und künftig für alle Daten,
  die der Assistent liest. Kalenderdaten, Sitzungs- und Traktandennummern bleiben stehen,
  Geburtsdaten gehen nie hinaus. Die Erkennung läuft in hocX selbst, ohne externen Dienst.
  Grenzen: nicht erfasste Spitznamen, Namen von Personen ausserhalb eurer Organisation, ungewöhnliche
  Schreibweisen (z. B. Nummern in Worten) und Beträge ohne Währung erkennt hocX nicht sicher. Ein
  Nachname, der auch ein Wort ist («Bach», «Wald»), bleibt nach einem Artikel («im Wald») stehen.
- Fragen und Antworten werden in hocX weder gespeichert noch protokolliert. hocX zählt je Frage nur
  Zeitpunkt, Bereich der Seite, Ergebnis (beantwortet, keine Quelle, abgelehnt …), Verbrauch und
  die freiwillige Bewertung. Diese Zahlen werden nach 90 Tagen gelöscht. Für das Kontingent führt
  hocX je Organisation und Monat nur Summen (verbrauchte Fragen, Anzahl je Art) ohne Bezug zu
  Personen; sie bleiben als Beleg bestehen.
- Antworten kommen ausschliesslich von einem europäischen KI-Anbieter (vorgesehen: Infomaniak,
  Schweiz), ohne Training mit euren Fragen.
