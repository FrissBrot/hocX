"""Testkorpus des Abschluss-Checks erzeugen (hocX 1.18, D2): rund 200 erfundene Musterprotokolle.

Alle Namen, Orte, Nummern und Ereignisse sind erfunden (Beispiel-Domains, Telefonnummern im
Muster 079 xxx xx xx ohne Bezug zu echten Personen). Grundlage sind von Hand geschriebene,
beschriftete Sätze (``POOL``): je Satz die Regeln, die ihn melden **sollen** - schwierige Fälle, die
nicht gemeldet werden dürfen (Vergangenes, Fristen, Absagen, Dank, Ferien, Statuten …), ausdrücklich
dabei. Das Skript setzt sie mit Füllsätzen je Organisationsart (Jugendverein, Vorstand Sportverein,
Elternrat, Chor, Turnverein) zu Protokollen zusammen, mit Sitzungsdaten über zwei Jahre (inklusive
Dezember/Januar für den Jahreswechsel und dem Schalttag 2028).

    python3 backend/tests/fixtures/close_check/build_corpus.py   # schreibt corpus.json daneben

Kontextabhängige Fälle tragen Angaben für den Messtest: ``existing_todo`` (es gibt schon eine
ähnliche Pendenz → keine Meldung), ``linked`` (Termin an diesem Tag ist schon verknüpft → keine
Meldung), ``org`` (Kontaktangabe der Organisation). Protokolle mit Stufe «vertraulich» erwarten keine
Vertraulich- und Kontaktdaten-Hinweise; Protokolle mit Anhang keine «siehe Anhang»-Hinweise.
"""
from __future__ import annotations

import json
import random
from datetime import date, timedelta
from pathlib import Path

OUT = Path(__file__).with_name("corpus.json")
SEED = 1690
COUNT = 200

FIRST = ["Lea", "Tim", "Nora", "Jonas", "Mia", "Luca", "Anna", "Noah", "Lara", "Elias", "Sara", "Levin", "Jana", "Nico",
         "Alina", "Ramon", "Selina", "Dario", "Fabienne", "Urs", "Beat", "Ruth", "Heidi", "Marco", "Corinne", "Reto",
         "Sandra", "Pascal", "Monika", "Andrea", "Simon", "Lena", "Matthias", "Petra", "Yannick", "Chiara"]
LAST = ["Muster", "Keller", "Brunner", "Huber", "Meier", "Graf", "Frei", "Baumann", "Steiner", "Wyss", "Zbinden", "Vogel",
        "Bach", "Schmid", "Gerber", "Fankhauser", "Rüegg", "Imhof", "Kälin", "Tanner"]
NICK = ["Flamme", "Kiwi", "Biber", "Smily", "Falco", "Momo", "Pfiff", "Tschipsy", "Luchs", "Mungg"]
WEEKDAY = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
MONTH = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]

ORG = {"email": "info@musterverein.example", "phone": "031 555 01 02", "iban": "CH93 0076 2011 6238 5295 7"}

# (Text, erwartete Regeln, Zusatz). Platzhalter: {A}/{B} Personen (Vorname, Übername oder ganzer Name),
# {D+n} Datum in n Tagen «14.3.», {D+n:Y} «14.03.2027», {D+n:L} «Samstag, 14. März», {D-n} vergangen,
# {NEXT} Wochentag für «nächsten …».
POOL: list[tuple[str, list[str], dict]] = [
    # ── Termine: melden ──────────────────────────────────────────────────
    ("{D+12:L}, 14 Uhr Waldputzete beim Pfadiheim.", ["text_event"], {}),
    ("Der Elternabend findet am {D+20} um 19.30 Uhr in der Aula statt.", ["text_event"], {}),
    ("Nächster Höck: {D+9} um 20 Uhr im Vereinslokal.", ["text_event"], {}),
    ("Die Generalversammlung ist am {D+40:Y} um 19 Uhr im Gemeindesaal.", ["text_event"], {}),
    ("Am {D+15} Probe um 19:30 im Probelokal.", ["text_event"], {}),
    ("Das Grümpelturnier findet am {D+60} auf dem Sportplatz statt.", ["text_event"], {}),
    ("Treffpunkt für den Ausflug: {D+25} um 8.15 Uhr am Bahnhof.", ["text_event"], {}),
    ("Sommerlager vom {D+90} bis {D+100}, Abfahrt 9 Uhr beim Schulhaus.", ["text_event"], {}),
    ("Wir treffen uns am {D+18} um 18 Uhr zum Grillabend.", ["text_event"], {}),
    ("Konzert in der Kirche am {D+33:L} um 17 Uhr.", ["text_event"], {}),
    ("Nächsten {NEXT} Training um 10 Uhr in der Turnhalle.", ["text_event"], {}),
    ("Die Vorstandssitzung findet neu am {D+14} um 19 Uhr statt.", ["text_event"], {}),
    ("Kuchenverkauf am {D+30} von 9 bis 12 Uhr auf dem Dorfplatz.", ["text_event"], {}),
    ("Papiersammlung am {D+11}, Treffpunkt 8 Uhr beim Werkhof.", ["text_event"], {}),
    ("Skitag am {D+45:Y}, Abfahrt um 7.30 Uhr.", ["text_event"], {}),
    ("Die Hauptprobe ist am {D+21} um 18:30 Uhr im Singsaal.", ["text_event"], {}),
    ("Heimspiel gegen Oberdorf am {D+13} um 15 Uhr.", ["text_event"], {}),
    ("Weihnachtsfeier am {D+16} im Pfarreiheim, Beginn 18 Uhr.", ["text_event"], {}),
    ("Der Schnuppertag findet am {D+27:L} statt, Treffpunkt beim Pfadiheim.", ["text_event"], {}),
    ("Die GV wurde auf den {D+35} um 19 Uhr verschoben.", ["text_event"], {}),
    ("Elternrat am {D+22} um 20 Uhr im Schulhaus.", ["text_event"], {}),
    ("Helfereinsatz für das Turnfest am {D+50} ab 7 Uhr.", ["text_event"], {}),
    ("Klausur des Vorstands am {D+31} im Clubhaus.", ["text_event"], {}),
    ("Die Chilbi ist am {D+70:Y}, wir haben einen Stand.", ["text_event"], {}),
    ("Abschlussfeier am {D+19} um 17 Uhr in der Mehrzweckhalle.", ["text_event"], {}),
    ("Fondue-Plausch am {D+24} um 19 Uhr in der Waldhütte.", ["text_event"], {}),
    ("Spielnachmittag am {D+17}, 14:00 Uhr bei der Badi.", ["text_event"], {}),
    ("Infoabend für neue Eltern am {D+29} um 19 Uhr.", ["text_event"], {}),
    ("Das Herbstlager beginnt am {D+80:L}, Treffpunkt Bahnhof.", ["text_event"], {}),
    ("Auftritt am Dorffest am {D+44} um 16 Uhr.", ["text_event"], {}),
    # ── Termine: nicht melden ─────────────────────────────────────────────
    ("Am {D-12} war der Chlausabend um 18 Uhr im Pfarreiheim.", [], {}),
    ("Die Waldputzete vom {D-20} fand bei schönem Wetter statt.", [], {}),
    ("Anmeldeschluss für das Lager ist der {D+30}.", [], {}),
    ("Das Training am {D+7} fällt aus.", [], {}),
    ("Kein Training während der Sommerferien vom {D+60} bis {D+95}.", [], {}),
    ("Am {D+14} hat Nora Geburtstag.", [], {}),
    ("Die Rechnung ist bis {D+30} zu bezahlen.", [], {}),
    ("Wann findet das nächste Lager statt?", [], {}),
    ("Siehe Traktandum 4.2. für die Details zum Lager.", [], {}),
    ("Das Protokoll der letzten Sitzung vom {D-28} wurde genehmigt.", [], {}),
    ("Der Ausflug am {D-5} wurde von 24 Kindern besucht.", [], {}),
    ("Die Hallenbelegung gilt ab {D+10}.", [], {}),
    ("Die Probe am {D+15} um 19:30 im Probelokal ist im Kalender eingetragen.", [], {"linked": 15}),
    ("Der Elternabend am {D+21} um 19 Uhr ist bereits verknüpft.", [], {"linked": 21}),
    ("Das Konzert war ein grosser Erfolg, rund 200 Personen waren da.", [], {}),
    ("Abgabetermin für die Fotos: {D+14}.", [], {}),
    ("Der Mitgliederbeitrag wird am {D+30} fällig.", [], {}),
    ("Ab {D+20} gilt der neue Hallenplan.", [], {}),
    ("Das Turnier am {D+12} wurde abgesagt.", [], {}),
    ("Die Sitzung dauert ca. 2 h.", [], {}),
    ("Version 2.1. des Reglements liegt vor.", [], {}),
    ("Die Ferien dauern bis {D+40}.", [], {}),
    ("Danke an alle für den tollen Anlass im Herbst!", [], {}),
    ("Am Samstag war das Training gut besucht.", [], {}),
    ("Der neue Kalender wird bis {D+30} verteilt.", [], {}),
    # ── Pendenzen: melden ─────────────────────────────────────────────────
    ("{A} organisiert bis Ende Monat die Zelte fürs Pfingstlager.", ["text_todo"], {}),
    ("{A} klärt bis {D+10} ab, ob die Turnhalle frei ist.", ["text_todo"], {}),
    ("{A} fragt bis zur nächsten Sitzung beim Hauswart nach.", ["text_todo"], {}),
    ("{A} schreibt bis {D+14} den Bericht für die Gemeinde.", ["text_todo"], {}),
    ("{A} bestellt bis {D+21} die neuen Trikots.", ["text_todo"], {}),
    ("{A} reserviert spätestens am {D+7} den Gemeindesaal.", ["text_todo"], {}),
    ("{A} kümmert sich bis {D+30} um die Sponsorenliste.", ["text_todo"], {}),
    ("{A} verschickt die Einladung zur GV bis {D+18}.", ["text_todo"], {}),
    ("{A} erstellt das Budget bis Ende {MONTH+1}.", ["text_todo"], {}),
    ("Material flicken → {A}, bis {D+12}.", ["text_todo"], {}),
    ("Offerte für den Car einholen ({A}, bis {D+20}).", ["text_todo"], {}),
    ("{A} und {B} planen bis {D+25} das Programm für den Elternabend.", ["text_todo"], {}),
    ("{A} aktualisiert bis Ende Monat die Webseite.", ["text_todo"], {}),
    ("{A} soll bis {D+9} die Hallenschlüssel zurückbringen.", ["text_todo"], {}),
    ("{A} informiert die Eltern bis {D+5} per Mail.", ["text_todo"], {}),
    ("{A} besorgt bis {D+11} die Getränke für den Apéro.", ["text_todo"], {}),
    ("{A} prüft bis {D+16} die Versicherungspolice.", ["text_todo"], {}),
    ("{A} überarbeitet bis {D+28} das Lagerkonzept.", ["text_todo"], {}),
    ("{A} ist bis {D+14} zuständig für die Helferliste.", ["text_todo"], {}),
    ("{A} kontaktiert bis {D+6} den Förster wegen der Waldputzete.", ["text_todo"], {}),
    ("{A} druckt bis {D+8} die Flyer.", ["text_todo"], {}),
    ("{A} sammelt bis {D+15} die Anmeldungen ein.", ["text_todo"], {}),
    ("{A} koordiniert bis {D+19} die Fahrdienste.", ["text_todo"], {}),
    ("{A} meldet die Mannschaft bis {D+10} beim Verband an.", ["text_todo"], {}),
    ("{A} entwirft bis Ende Monat das neue Logo.", ["text_todo"], {}),
    ("{A} wird bis {D+20} die Jahresrechnung vorbereiten.", ["text_todo"], {}),
    ("{A} putzt bis {D+4} das Materiallager.", ["text_todo"], {}),
    ("{A} holt bis {D+3} die Bänke beim Werkhof.", ["text_todo"], {}),
    ("{A} klärt mit der Gemeinde bis {D+12}, ob wir den Platz nutzen dürfen.", ["text_todo"], {}),
    ("{A} sucht bis {D+30} eine Nachfolge für das Kassieramt.", ["text_todo"], {}),
    # ── Pendenzen: nicht melden ───────────────────────────────────────────
    ("{A} hat die Zelte bereits organisiert.", [], {}),
    ("{A} hat bis {D-3} die Rechnungen verschickt.", [], {}),
    ("{A} ist bis {D+20} in den Ferien.", [], {}),
    ("Danke an {A} für die Organisation des Lagers.", [], {}),
    ("{A} berichtet vom Leiterkurs.", [], {}),
    ("Die Zelte müssen bis Ende Monat geflickt werden.", [], {}),
    ("Wer organisiert bis Ende Monat die Zelte?", [], {}),
    ("{A} organisiert die Zelte fürs Lager.", ["text_todo"], {"existing_todo": "Zelte fürs Lager organisieren", "expect": []}),
    ("{A} bestellt bis {D+21} die neuen Trikots für die Junioren.", [], {"existing_todo": "Neue Trikots für die Junioren bestellen"}),
    ("{A} erledigt bis {D+10} die Abrechnung, erledigt ✓.", [], {}),
    ("{A} war krank und konnte nicht kommen.", [], {}),
    ("{A} gratuliert {B} zum Geburtstag.", [], {}),
    ("{A} übernimmt das Amt nicht mehr.", [], {}),
    ("{A} wurde bis {D+300} als Präsidentin gewählt.", [], {}),
    ("{A} leitet die Sitzung.", [], {}),
    ("{A} und {B} waren entschuldigt.", [], {}),
    ("Applaus für {A}!", [], {}),
    ("{A} macht bis {D+14} Ferien im Tessin.", [], {}),
    ("Der Vorstand prüft bis {D+30} die Anschaffung eines Beamers.", [], {}),
    ("{A} stellt das neue Lagerkonzept vor.", [], {}),
    # ── Vertraulich: melden ───────────────────────────────────────────────
    ("{A} hatte einen Unfall und liegt im Spital.", ["text_confidential"], {}),
    ("{A} hat ein Arztzeugnis bis Ende Monat eingereicht.", ["text_confidential"], {}),
    ("Ein Kind hat sich im Lager das Bein gebrochen.", ["text_confidential"], {}),
    ("{A} erhält eine Verwarnung wegen wiederholtem Fehlen.", ["text_confidential"], {}),
    ("Es gab Streit zwischen {A} und {B} wegen der Einteilung.", ["text_confidential"], {}),
    ("{A} hat Schulden beim Verein und bittet um Ratenzahlung.", ["text_confidential"], {}),
    ("Für {A} wird ein Beitragserlass beantragt.", ["text_confidential"], {}),
    ("Ein Mitglied wurde wegen Belästigung ausgeschlossen.", ["text_confidential"], {}),
    ("{A} ist wegen einer Depression länger krank.", ["text_confidential"], {}),
    ("Die Mutter von {A} hat sich über Mobbing beschwert.", ["text_confidential"], {}),
    ("{A} braucht wegen Diabetes besondere Betreuung im Lager.", ["text_confidential"], {}),
    ("Gegen einen Leiter wurde ein Vorwurf erhoben.", ["text_confidential"], {}),
    ("{A} wird nach der Operation sechs Wochen fehlen.", ["text_confidential"], {}),
    ("Der Lohn von {A} als Trainerin wird angepasst.", ["text_confidential"], {}),
    ("Ein Spieler wurde nach dem Spiel von der Polizei befragt.", ["text_confidential"], {}),
    ("{A} hat finanzielle Schwierigkeiten und kann das Lager nicht bezahlen.", ["text_confidential"], {}),
    ("{A} ist schwanger und pausiert ab Frühling.", ["text_confidential"], {}),
    ("Ein Kind nimmt Medikamente, die Leitung ist informiert.", ["text_confidential"], {}),
    # ── Vertraulich: nicht melden ────────────────────────────────────────
    ("Die Unfallversicherung des Vereins wird erneuert.", [], {}),
    ("Erste-Hilfe-Kurs für alle Leiter am Wochenende.", [], {}),
    ("Das Notfallblatt für das Lager ist aktualisiert.", [], {}),
    ("Das Konzept zur Konfliktlösung wurde verabschiedet.", [], {}),
    ("Die Krankenkasse sponsert neue Trikots.", [], {}),
    ("Im Lager gab es keine Verletzungen, alle sind gesund zurück.", ["text_confidential"], {"expect": []}),
    ("Der Arzt im Dorf hat sein Praxisjubiläum.", [], {}),
    ("Das Spital stellt uns den Parkplatz zur Verfügung.", [], {}),
    ("Der Streit um den Hallenplan ist beigelegt.", [], {}),
    ("Die Löhne der Hauswarte zahlt die Gemeinde.", [], {}),
    ("Die Polizei regelt am Umzug den Verkehr.", [], {}),
    ("Unfallverhütung ist Thema am Leiterkurs.", [], {}),
    # ── Kontaktdaten: melden ──────────────────────────────────────────────
    ("Neue Adresse von {A}: Lindenstrasse 12, 3000 Bern, sie wohnt jetzt dort.", ["contacts_in_text"], {}),
    ("{A} ist erreichbar unter 079 555 12 34.", ["contacts_in_text"], {}),
    ("Mail von {A}: vorname.nachname@example.ch", ["contacts_in_text"], {}),
    ("Die IBAN von {A} für die Spesen ist CH56 0483 5012 3456 7800 9.", ["contacts_in_text"], {}),
    ("Bitte Anmeldungen an lena.beispiel@example.org senden.", ["contacts_in_text"], {}),
    ("Handy der Lagerleitung: +41 79 555 98 76.", ["contacts_in_text"], {}),
    ("Kontakt Eltern: 078 555 44 33 (Familie {LAST}).", ["contacts_in_text"], {}),
    ("AHV-Nummer von {A}: 756.1234.5678.97 für die J+S-Meldung.", ["contacts_in_text"], {}),
    ("Rückfragen an tim.muster@example.com oder 076 555 11 22.", ["contacts_in_text"], {}),
    ("{A} zügelt an die Bahnhofstrasse 5 in 8000 Zürich, neue Adresse ab sofort.", ["contacts_in_text"], {}),
    # ── Kontaktdaten: nicht melden ───────────────────────────────────────
    ("Anmeldungen bitte an info@musterverein.example.", [], {"org": True}),
    ("Das Sekretariat ist unter 031 555 01 02 erreichbar.", [], {"org": True}),
    ("Einzahlungen auf unser Konto CH93 0076 2011 6238 5295 7.", [], {"org": True}),
    ("Treffpunkt ist an der Hauptstrasse 3 beim Brunnen.", [], {}),
    ("Fragen an den Vorstand: vorstand@musterverein.example.", [], {}),
    ("Die Telefonkette wird überarbeitet.", [], {}),
    ("Das Lager kostet CHF 180 pro Kind.", [], {}),
    ("Spiel endet 3:2 für uns.", [], {}),
    # ── Platzhalter ───────────────────────────────────────────────────────
    ("Budget: ???", ["placeholder_text"], {}),
    ("Kosten Car: CHF xxx", ["placeholder_text"], {}),
    ("TODO: Zahlen nachtragen.", ["placeholder_text"], {}),
    ("Rückmeldung der Gemeinde: [...]", ["placeholder_text"], {}),
    ("Ort: TBD", ["placeholder_text"], {}),
    ("Referent: ???", ["placeholder_text"], {}),
    ("Wer kommt mit? Mal schauen …", [], {}),
    ("Die Frage der Hallenzeiten bleibt offen.", [], {}),
    ("Grösse XXL ist ausverkauft.", [], {}),
    ("Es gibt noch viel zu tun...", [], {}),
    # ── Anhang ────────────────────────────────────────────────────────────
    ("Die Jahresrechnung liegt bei, siehe Anhang.", ["attachment_missing"], {}),
    ("Das Lagerbudget ist im Anhang.", ["attachment_missing"], {}),
    ("Details siehe Beilage.", ["attachment_missing"], {}),
    ("Beiliegend das Programm für den Elternabend.", ["attachment_missing"], {}),
    ("Siehe Anhang 2 der Statuten.", [], {}),
    ("Die Einladung mit dem Anhang ging per E-Mail an alle.", [], {}),
    ("Ein Anhang zum Reglement wird erarbeitet.", [], {}),
    ("Das Material ist im Anhänger verstaut.", [], {}),
]

# Zweiter, bewusst unabhängiger Satz-Pool (``set: holdout``): nach dem Schreiben NICHT zum Abstimmen der
# Regeln verwendet. Freiere Formulierungen, Umschreibungen und Fälle, die Stufe 1 absichtlich nicht
# findet (Umschreibung ohne Frist, Vertrauliches ohne Schlüsselwort) - die Quoten dieses Teils sind die
# ehrlichere Schätzung für den Betrieb.
HOLDOUT: list[tuple[str, list[str], dict]] = [
    ("Lagerputz am Sa {D+6} ab 9h.", ["text_event"], {}),
    ("Nächstes Training: Di. {D+3}, 18.00-19.30", ["text_event"], {}),
    ("GV {D+50:Y} im Rest. Sternen", ["text_event"], {}),
    ("Am {D+10} gehts los mit dem Kletterkurs, 13:30 beim Eingang Kletterhalle.", ["text_event"], {}),
    ("Mitgliederversammlung: {D+40:L} 20.00 Uhr", ["text_event"], {}),
    ("Wir planen am {D+25} einen Ausflug in den Seilpark.", ["text_event"], {}),
    ("Der Samichlaus kommt am {D+8} um 17 Uhr in den Wald.", ["text_event"], {}),
    ("Die Leiter treffen sich am {D+5} zur Lagerplanung bei {A} zuhause.", ["text_event"], {}),
    ("Saisonstart ist am {D+30}.", ["text_event"], {}),
    ("Probeweekend {D+20} bis {D+22} in Fiesch.", ["text_event"], {}),
    ("{D+15}: Kinoabend für alle Wölfe (Start 18:00).", ["text_event"], {}),
    ("Die Offerte ist gültig bis {D+30}.", [], {}),
    ("Seit dem {D-40} haben wir einen neuen Kassier.", [], {}),
    ("Die Beitragsrechnungen wurden am {D-10} verschickt.", [], {}),
    ("Der Kurs vom {D+20} ist leider schon ausgebucht, wir nehmen nicht teil.", [], {}),
    ("Bitte bis {D+7} Bescheid geben, wer am Lager hilft.", [], {}),
    ("Am {D+3} ist Schulschluss, danach Ferien.", [], {}),
    ("Das Lager vom letzten Sommer kostete CHF 12'400.", [], {}),
    ("Ab dem {D+14} trainieren wir wieder um 18 Uhr in der Halle.", [], {}),
    ("Zahlungsfrist {D+30}.", [], {}),
    ("Die Turnhalle ist vom {D+40} bis {D+54} geschlossen.", [], {}),
    ("Flamme schaut bis nächste Woche nach neuen Blachen.", ["text_todo"], {"nickname": "Flamme"}),
    ("Offerten einholen: {A}, bis {D+20}", ["text_todo"], {}),
    ("{A} übernimmt die Kommunikation mit der Presse.", ["text_todo"], {}),
    ("{A} kümmert sich ums Material fürs Lager.", ["text_todo"], {}),
    ("Bis zur nächsten Sitzung klärt {A} die Versicherungsfrage.", ["text_todo"], {}),
    ("Pendenz {A}: Hallenmiete bezahlen bis {D+10}.", ["text_todo"], {}),
    ("{A} meldet sich bis Freitag bei {B}.", ["text_todo"], {}),
    ("{A} bis {D+5} abwesend.", [], {}),
    ("{A} hat sich bereit erklärt, das Lager zu leiten.", [], {}),
    ("Laut {A} dauert die Renovation bis Ende Monat.", [], {}),
    ("{A} macht seit drei Jahren das Protokoll.", [], {}),
    ("{A} bleibt bis Ende Jahr im Vorstand.", [], {}),
    ("{A} wird bis {D+60} als Kassierin amten.", [], {}),
    ("{A} stellt bis Ende Monat ihr Amt zur Verfügung.", [], {}),
    ("{A} fällt wegen eines Bandscheibenvorfalls aus.", ["text_confidential"], {}),
    ("Die Eltern von {A} trennen sich, bitte Rücksicht nehmen.", ["text_confidential"], {}),
    ("{A} wurde beim Rauchen im Lager erwischt und nach Hause geschickt.", ["text_confidential"], {}),
    ("{A} kann den Mitgliederbeitrag dieses Jahr nicht bezahlen.", ["text_confidential"], {}),
    ("Ein Kind hatte im Lager eine allergische Reaktion.", ["text_confidential"], {}),
    ("{A} ist an Krebs erkrankt.", ["text_confidential"], {}),
    ("Wir sammeln am Sponsorenlauf für die Krebsliga.", [], {}),
    ("{A} hat sich beim Training leicht verletzt, alles wieder gut.", [], {}),
    ("Der Streitwagen für den Umzug ist fertig gebaut.", [], {}),
    ("Konflikte bei der Hallenbelegung mit dem Turnverein sind gelöst.", [], {}),
    ("{A} hat eine neue Handynummer: 079 555 67 89.", ["contacts_in_text"], {}),
    ("Spesen bitte auf CH12 3456 7890 1234 5678 9 ({A}) überweisen.", ["contacts_in_text"], {}),
    ("Neue E-Mail von {A}: a.beispiel@example.net", ["contacts_in_text"], {}),
    ("{A} wohnt neu an der Gartenstrasse 7, 4500 Solothurn.", ["contacts_in_text"], {}),
    ("Halle: Sportweg 2, 3000 Bern.", [], {}),
    ("Bestellungen über die Webseite der Organisation.", [], {}),
    ("Im Notfall immer zuerst 144 anrufen.", [], {}),
    ("Das Sekretariat 031 555 01 02 ist wieder besetzt.", [], {"org": True}),
    ("Datum: ??", ["placeholder_text"], {}),
    ("Leitung: N.N.", ["placeholder_text"], {}),
    ("Kosten: CHF ...", ["placeholder_text"], {}),
    ("Wer macht was???", [], {}),
    ("Die Präsentation von {A} ist angehängt.", ["attachment_missing"], {}),
    ("Offerte siehe Beilage.", ["attachment_missing"], {}),
    ("Der Anhänger muss zur Prüfung.", [], {}),
    ("Im Anhang der Einladung stand die Traktandenliste.", [], {}),
]

FILLER = {
    "jugendverein": [
        "Die Leiterinnen und Leiter berichten von den letzten Übungen.",
        "Die Wölfli waren im Wald und haben eine Seilbrücke gebaut.",
        "Das Materiallager ist aufgeräumt, es fehlen zwei Blachen.",
        "Für das Pfingstlager haben sich bisher 23 Kinder angemeldet.",
        "Die neue Stufenleitung stellt sich kurz vor.",
        "Die Abteilung zählt aktuell 64 Mitglieder.",
        "Der J+S-Kurs war lehrreich und alle haben bestanden.",
        "Das Lagerhaus in Grindelwald ist reserviert.",
        "Die Spendenaktion hat CHF 1'250 eingebracht.",
        "Das Pfadiheim braucht einen neuen Anstrich.",
    ],
    "vorstand": [
        "Der Präsident begrüsst die Anwesenden.",
        "Das Protokoll wird ohne Änderungen genehmigt.",
        "Die Kasse schliesst mit einem kleinen Gewinn ab.",
        "Der Vorstand diskutiert die Anschaffung neuer Bälle.",
        "Die Mitgliederzahl ist stabil bei 112.",
        "Der Sponsorenvertrag mit der Bäckerei läuft weiter.",
        "Die Junioren spielen neu in der Gruppe 3.",
        "Der Platzwart meldet, dass der Rasen gut aussieht.",
        "Die Hallenzeiten bleiben im Winter gleich.",
        "Es werden keine weiteren Anträge gestellt.",
    ],
    "elternrat": [
        "Die Schulleitung informiert über den neuen Stundenplan.",
        "Der Elternrat unterstützt das Projekt Pausenplatz.",
        "Die Velo-Prüfung findet wie jedes Jahr statt.",
        "Es wurden 14 Rückmeldungen zur Umfrage abgegeben.",
        "Die Kasse des Elternrats ist ausgeglichen.",
        "Die Delegierten berichten aus den Klassen.",
        "Das Znüni-Projekt wird weitergeführt.",
        "Die Schulreise der 3. Klasse war ein Erfolg.",
        "Die Bibliothek sucht weiterhin Helferinnen.",
        "Das Thema Schulweg wird an der nächsten Sitzung vertieft.",
    ],
    "chor": [
        "Die Dirigentin stellt das neue Programm vor.",
        "Die Tenöre brauchen dringend Verstärkung.",
        "Die Notenblätter sind verteilt.",
        "Der Chor zählt 38 aktive Sängerinnen und Sänger.",
        "Die Einsingübungen werden verlängert.",
        "Die Kollekte beim letzten Konzert betrug CHF 860.",
        "Das Repertoire für den Advent steht fest.",
        "Die Kleiderfrage für die Auftritte ist geklärt.",
        "Es wird über eine Chorreise abgestimmt.",
        "Die Stimmproben laufen gut.",
    ],
    "turnverein": [
        "Die Riegenleiter berichten aus den Riegen.",
        "Die Geräte in der Halle wurden geprüft.",
        "Die Jugendriege hat neun neue Mitglieder.",
        "Am Turnfest erreichte der Verein den 5. Rang.",
        "Die Abrechnung der Abendunterhaltung ist abgeschlossen.",
        "Der Getränkestand bleibt in der Verantwortung des Vereins.",
        "Die Kampfrichter werden für die neue Saison gemeldet.",
        "Das Leiterteam ist vollständig.",
        "Die Halle wird im Sommer renoviert.",
        "Die Ehrenmitglieder werden zur Jahresfeier eingeladen.",
    ],
}
TITLES = ["Begrüssung", "Mitteilungen", "Anlässe", "Finanzen", "Material", "Anträge", "Personelles", "Verschiedenes", "Rückblick", "Ausblick"]


def _fmt(day: date, style: str) -> str:
    if style == "Y":
        return f"{day.day:02d}.{day.month:02d}.{day.year}"
    if style == "L":
        return f"{WEEKDAY[day.weekday()]}, {day.day}. {MONTH[day.month - 1]}"
    return f"{day.day}.{day.month}."


def _render(template: str, protocol_date: date, persons: list[dict], rng: random.Random) -> tuple[str, list[str]]:
    used: list[str] = []
    text = template

    def name(person: dict) -> str:
        choice = rng.random()
        if choice < 0.15 and person.get("nickname"):
            return person["nickname"]
        if choice < 0.3:
            return f"{person['first']} {person['last']}"
        return person["first"]

    for slot, person in (("{A}", persons[0]), ("{B}", persons[1])):
        if slot in text:
            text = text.replace(slot, name(person))
            used.append(person["ref"])
    text = text.replace("{LAST}", persons[0]["last"])
    text = text.replace("{NEXT}", WEEKDAY[rng.choice([1, 3, 5])])
    month_next = (protocol_date.month % 12) + 1
    text = text.replace("{MONTH+1}", MONTH[month_next - 1])
    while "{D" in text:
        start = text.index("{D")
        end = text.index("}", start)
        token = text[start + 2:end]
        style = ""
        if ":" in token:
            token, style = token.split(":")
        day = protocol_date + timedelta(days=int(token))
        text = text[:start] + _fmt(day, style) + text[end + 1:]
    return text, used


def _protocol_dates(rng: random.Random) -> list[date]:
    days: list[date] = []
    start = date(2026, 1, 8)
    for index in range(COUNT):
        days.append(start + timedelta(days=index * 4 + rng.randint(0, 3)))
    # Jahreswechsel und Schaltjahr ausdrücklich
    days[10] = date(2026, 12, 15)
    days[11] = date(2026, 12, 30)
    days[12] = date(2027, 1, 2)
    days[13] = date(2028, 2, 20)
    days[14] = date(2027, 12, 20)
    return days


def build() -> dict:
    rng = random.Random(SEED)
    kinds = list(FILLER)
    protocols = []
    positives = [entry for entry in POOL if entry[1]]
    negatives = [entry for entry in POOL if not entry[1]]
    for index, protocol_date in enumerate(_protocol_dates(rng)):
        kind = kinds[index % len(kinds)]
        people = []
        for ref in range(6):
            people.append({
                "ref": f"p{index}-{ref}", "first": rng.choice(FIRST), "last": rng.choice(LAST),
                "nickname": rng.choice(NICK) if rng.random() < 0.3 else "",
            })
        # Vornamen innerhalb eines Protokolls eindeutig (sonst ist die Zuordnung mehrdeutig)
        seen: set[str] = set()
        for person in people:
            while person["first"] in seen:
                person["first"] = rng.choice(FIRST)
            seen.add(person["first"])
        level = 2 if index % 10 == 7 else 1
        has_attachments = index % 9 == 4
        existing_todos: list[str] = []
        linked: list[str] = []
        blocks = []
        # Jedes Protokoll bekommt 2-4 Positive und 2-4 schwierige Negative, verteilt auf die Blöcke
        chosen = [(*entry, "tuned") for entry in rng.sample(positives, rng.randint(2, 4)) + rng.sample(negatives, rng.randint(2, 4))]
        chosen += [(*entry, "holdout") for entry in rng.sample(HOLDOUT, rng.randint(1, 2))]
        rng.shuffle(chosen)
        block_count = rng.randint(4, 7)
        slots: list[list] = [[] for _ in range(block_count)]
        for entry in chosen:
            slots[rng.randrange(block_count)].append(entry)
        for block_index in range(block_count):
            sentences = []
            for _ in range(rng.randint(1, 3)):
                sentences.append({"text": rng.choice(FILLER[kind]), "expect": []})
            for template, expect, extra, part in slots[block_index]:
                pair = rng.sample(people, 2)
                if extra.get("nickname"):
                    pair[0] = {**pair[0], "nickname": extra["nickname"]}
                    next(person for person in people if person["ref"] == pair[0]["ref"])["nickname"] = extra["nickname"]
                text, _used = _render(template, protocol_date, pair, rng)
                expected = list(extra.get("expect", expect))
                if extra.get("existing_todo"):
                    existing_todos.append(extra["existing_todo"])
                    expected = [rule for rule in expected if rule != "text_todo"]
                if extra.get("linked"):
                    linked.append((protocol_date + timedelta(days=extra["linked"])).isoformat())
                if level >= 2:
                    expected = [rule for rule in expected if rule not in ("text_confidential", "contacts_in_text")]
                if has_attachments:
                    expected = [rule for rule in expected if rule != "attachment_missing"]
                sentences.append({"text": text, "expect": expected, "set": part})
            rng.shuffle(sentences)
            # Mal eine Zeile je Satz (Aufzählung), mal Fliesstext
            joiner = "\n" if rng.random() < 0.5 else " "
            blocks.append({
                "ref": f"b{index}-{block_index}", "title": TITLES[block_index % len(TITLES)],
                "text": joiner.join(sentence["text"] for sentence in sentences), "sentences": sentences,
            })
        protocols.append({
            "id": f"{kind}-{index:03d}", "kind": kind, "protocol_date": protocol_date.isoformat(), "level": level,
            "has_attachments": has_attachments, "people": people, "existing_todos": existing_todos,
            "linked_event_dates": linked, "org": ORG, "blocks": blocks,
        })
    return {
        "_hinweis": "Erfundene Musterprotokolle für den Messtest des Abschluss-Checks. Erzeugt von build_corpus.py, nicht von Hand ändern.",
        "seed": SEED,
        "protocols": protocols,
    }


if __name__ == "__main__":
    data = build()
    # Ein Protokoll je Zeile: lesbare Diffs ohne grosse Einrückung
    lines = ",\n".join(json.dumps(protocol, ensure_ascii=False) for protocol in data["protocols"])
    head = {key: value for key, value in data.items() if key != "protocols"}
    OUT.write_text(json.dumps(head, ensure_ascii=False)[:-1] + ', "protocols": [\n' + lines + "\n]}\n", encoding="utf-8")
    print(f"geschrieben: {OUT}")
