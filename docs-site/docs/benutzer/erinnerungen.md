# Pendenzen in Apple Erinnerungen {#erinnerungen}

Unter *Mein Profil › Verbindungen* zeigt hocX deine Pendenzen als eigene Liste in
**Apple Erinnerungen** auf iPhone, iPad und Mac – oder in anderen Aufgaben-Apps (Android mit
DAVx⁵, Thunderbird). Jedes Gerät bekommt eine eigene Verbindung mit eigenem Passwort.

## Was du siehst {#inhalt}

- Standard: **deine** Pendenzen (wo du verantwortlich bist). Unter *Mehr Optionen* auch alle
  Pendenzen, die du in hocX siehst, und ein **Tag-Filter** («mindestens einer der Tags»).
- Offene Pendenzen mit Titel, Fälligkeit, Protokoll und Verantwortlichen; erledigte bleiben
  30 Tage unter «Erledigte» sichtbar. Abgebrochene erscheinen nicht.
- Ein Link führt zur Pendenz bzw. zum Protokoll in hocX.

## Einrichten auf iPhone oder iPad {#iphone}

1. *Mein Profil › Verbindungen*, bei *Pendenzen in Apple Erinnerungen* *Einrichten* (bzw.
   *Weiteres Gerät verbinden*) wählen, dann *iPhone oder iPad* und *Weiter*. Am Computer erscheint ein QR-Code – mit der Kamera des iPhones scannen. Auf dem
   iPhone selbst direkt *Profil laden* antippen.

    ![Profil laden](../assets/erinnerungen/1-profil-laden.svg)

2. *Zulassen* bestätigen – das Profil wird geladen.

    ![Zulassen](../assets/erinnerungen/2-zulassen.svg)

3. *Einstellungen* öffnen. Ganz oben steht *Profil geladen* – antippen.

    ![Einstellungen](../assets/erinnerungen/3-einstellungen.svg)

4. *Installieren* antippen und den Gerätecode eingeben. Der Hinweis *Nicht überprüft* ist normal:
   das Profil ist nicht signiert, kommt aber direkt von deiner hocX-Adresse.

    ![Installieren](../assets/erinnerungen/4-installieren.svg)

5. *Erinnerungen* öffnen – die Liste «hocX – Pendenzen (…)» erscheint nach kurzer Zeit. In hocX
   steht dann *Verbindung erkannt* mit dem Zeitpunkt des Abrufs.

    ![Liste in Erinnerungen](../assets/erinnerungen/5-erinnerungen.svg)

Der Link zum Profil gilt **10 Minuten und nur einmal**. Abgelaufen? Im Assistenten *Neuen Link
erzeugen*.

## Einrichten auf dem Mac {#mac}

1. Im Assistenten *Mac* wählen, *Profil herunterladen* und die Datei im Ordner *Downloads* öffnen.

    ![Profil auf dem Mac](../assets/erinnerungen/mac-profil.svg)

2. *Systemeinstellungen › Allgemein › Geräteverwaltung* (ältere macOS: *Datenschutz & Sicherheit ›
   Profile*): das Profil doppelklicken und *Installieren*.
3. *Erinnerungen* öffnen – die Liste steht in der Seitenleiste.

Ein iPhone lässt sich auch vom Mac aus einrichten: *iPhone oder iPad* wählen und den QR-Code
scannen.

![QR-Code am Computer](../assets/erinnerungen/mac-qr-code.svg)

## Andere Geräte (Android, Thunderbird) {#andere}

- **Android:** [DAVx⁵](https://www.davx5.com/) installieren, *Mit URL und Benutzername anmelden*,
  *Server*, *Benutzername* und *Passwort* aus dem Assistenten eintragen und die Liste aktivieren.
  Angezeigt werden die Pendenzen z. B. in jtx Board oder Tasks.org.
- **Thunderbird:** *Neuer Kalender › Im Netzwerk*, Benutzername und Server eintragen. Findet
  Thunderbird die Liste nicht, die *Direkte Adresse der Liste* verwenden.

## Von Hand einrichten (Rückfall) {#manuell}

Falls das Profil nicht geht: im Assistenten *Lieber von Hand einrichten*. Server, Benutzername und
Passwort lassen sich kopieren.

- **iPhone/iPad:** *Einstellungen › Apps › Erinnerungen › Accounts › Account hinzufügen › Andere ›
  CalDAV-Account hinzufügen* (ältere iOS: *Einstellungen › Erinnerungen › Accounts*).
- **Mac:** *Systemeinstellungen › Internetaccounts › Account hinzufügen › Andere › CalDAV-Account*,
  Accounttyp *Manuell*.

Das Passwort wird **nur einmal angezeigt** und gilt nur für dieses Gerät – es ist nicht dein
hocX-Passwort.

## Abhaken {#abhaken}

Standardmässig ist die Liste **nur zum Anschauen**. Unter *Mehr Optionen* kannst du *Abhaken in der
App erledigt die Pendenz in hocX* einschalten. Dann gilt:

- Nur **erledigt** bzw. **wieder offen** wird übernommen – und nur bei Pendenzen, die du in hocX
  selbst erledigen darfst. Titel, Fälligkeit, Löschen oder neue Erinnerungen übernimmt hocX nie;
  beim nächsten Abruf zeigt das Gerät wieder den Stand von hocX.
- **Mit zweitem Faktor (MFA):** Nutzt dein Konto einen zweiten Faktor oder verlangt ihn der Verein,
  ersetzt beim Abhaken das Gerätepasswort diese Anmeldung – wer das Gerät hat, kann deine Pendenzen
  erledigen. Der Assistent weist darauf hin. Schränke die Verbindung auf das Nötige ein (*Nur meine
  Pendenzen*, Tag-Filter; Knopf *Empfohlene Einschränkung übernehmen*) und entferne das Gerät sofort,
  wenn es verloren geht.
- Der Verein kann das Abhaken für alle sperren (*Einstellungen › Zugangslinks › Abhaken aus
  Kalender-Apps erlauben*). Dann steht in der Verbindung «Verein erlaubt kein Abhaken».

## Sicherheit {#sicherheit}

- Jede Verbindung hat einen zufälligen Benutzernamen und ein eigenes Passwort. hocX speichert nur
  einen Hash davon. Das Passwort steht nie in einer Adresse.
- *Neues Passwort* macht das alte sofort ungültig; *Widerrufen* trennt das Gerät. Nach «überall
  abmelden» oder einem Passwortwechsel wird die Verbindung ungültig («Passwort widerrufen – neu
  einrichten»).
- Vereins-Admins sehen alle Geräte unter *Einstellungen › Zugangslinks*.
- Technisch ist das ein CalDAV-Konto (verschlüsselt über HTTPS).
