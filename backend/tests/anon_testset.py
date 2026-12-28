"""Testset der Pseudonymisierung (hocX 1.17, Paket ANON): deutsche, schweizerische (auch Mundart),
französische und italienische Beispieltexte - nur erfundene Testdaten.

Je Fall: Text, ``secrets`` (müssen vor dem Senden verschwinden: Treffer) und ``keeps`` (müssen
unverändert ankommen: sonst Fehlalarm). ``tests/test_claude_access_anon.py`` misst daraus Trefferquote
und Fehlalarmquote und verlangt die Schwellen ``MIN_RECALL``/``MAX_FALSE_ALARM``.

Bekannte Grenzen stehen bewusst NICHT als ``secrets`` drin, sondern in ``KNOWN_LIMITS`` (gemessen,
nicht verlangt): nicht erfasste Spitznamen, Namen Aussenstehender, Zahlen in Worten.
"""
from __future__ import annotations

from datetime import date

from app.claude_access.anon import KnownEntities

MIN_RECALL = 0.97
MAX_FALSE_ALARM = 0.03

KNOWN = KnownEntities(
    people=(
        (1, "Anna", "Muster", None, None),
        (2, "Martin", "Bach", None, "Gisi"),
        (3, "Lea", "Wald", None, None),
        (4, "Fränzi", "Bärtschi", None, "Flamme"),
        (5, "Ueli", "Gisler", None, None),
        (6, "Vreni", "Zbinden", None, "Vreneli"),
        (7, "Hansruedi", "Brönnimann", "Hansruedi B.", None),
        (8, "Jean-Luc", "Dubois", None, None),
        (9, "Chiara", "Rossi", None, None),
        (10, "Hans", "Frei", None, None),
        (11, "Daniel", "Klein", None, None),
        (12, "Peter", "Koch", None, "Pesche"),
        (13, "Li", "Wu", None, None),
        (14, "Rosa", "Stein", None, None),
        # Geschäftspartner ohne Konto (1.19 GP1, z. B. Elternteil): eigener Schlüssel
        (("bp", 1), "Regula", "Imboden", None, None),
    ),
    organisations=("Pfadi Wolfsberg",),
    partners=("Cevi Glattal", "Jubla Seebach", "Holzbau Schmid AG"),
    addresses=("Bahnhofstrasse 12", "Im Grund 7"),
    places=(("8001", "Zürich"), ("3700", "Spiez")),
    birthdates=(date(1990, 3, 14), date(2011, 7, 2)),
    # Einträge von Listen, aus denen Abgaben entstehen (1.19, A14): Sponsoren, Lieferanten
    entries=("Bäckerei Hubacher", "Garage Zollinger GmbH", "Café Seeblick"),
    # Geschäftspartner als strukturiertes Feld (1.19, Lieferant einer Rechnung): derselbe Platzhalter wie im Text
    partner_refs=((21, "R", "holzbau schmid ag", "Holzbau Schmid AG"), (22, "P", ("bp", 1), "Regula Imboden")),
    # Titel vertraulicher Projekte, die die fragende Person sieht (1.19, P9); interne Projekttitel gehören nicht dazu
    projects=((31, "Umbau Villa Sonnenhalde"), (32, "Fusion mit Nachbarabteilung")),
)

CASES: list[tuple[str, list[str], list[str]]] = [
    # ── Namen, die auch Wörter sind ─────────────────────────────────────
    ("Martin Bach leitet das Lager am Bach.", ["Martin Bach"], ["am Bach", "Lager"]),
    ("Lea Wald und ihre Gruppe übernachten im Wald.", ["Lea Wald"], ["im Wald", "Gruppe"]),
    ("Bach meldet sich für das Pfingstlager ab.", ["Bach meldet"], ["Pfingstlager"]),
    ("Wald hat den Bericht geschrieben.", ["Wald hat"], ["Bericht"]),
    ("Hans Frei ist am Samstag frei.", ["Hans Frei"], ["frei."]),
    ("Daniel Klein findet das Zelt zu klein.", ["Daniel Klein"], ["zu klein"]),
    ("Koch bringt den Kochtopf, Peter Koch kocht.", ["Koch bringt", "Peter Koch"], ["Kochtopf", "kocht"]),
    ("Rosa Stein legt einen Stein auf den Weg.", ["Rosa Stein"], ["einen Stein"]),
    ("Der Bericht von Bach kam spät, mit Wald habe ich telefoniert.", ["von Bach", "mit Wald"], ["Bericht"]),
    ("Für Koch und Stein gibt es ein Geschenk.", ["Für Koch", "Stein gibt"], ["Geschenk"]),
    # ── Mundart und Übernamen ───────────────────────────────────────────
    ("Dr Ueli het gseit, s Vreni chunnt am Samschtig.", ["Ueli", "Vreni"], ["Samschtig", "gseit"]),
    ("Am Vreneli sini Nummere isch 079 123 45 67.", ["Vreneli", "079 123 45 67"], ["sini Nummere"]),
    ("Gisi und Flamme händ s Zält ufgstellt.", ["Gisi", "Flamme"], ["Zält"]),
    ("Pesche bringt d Fahne, Fränzi Bärtschi s Znüni.", ["Pesche", "Fränzi Bärtschi"], ["Fahne", "Znüni"]),
    ("Hansruedi B. und Gisler sind zuständig.", ["Hansruedi B.", "Gisler"], ["zuständig"]),
    ("Fränzis Velo steht vor dem Pfadiheim.", ["Fränzi"], ["Velo", "Pfadiheim"]),
    ("FLAMME und gisi sind krank.", ["FLAMME", "gisi"], ["krank"]),
    # ── Französisch / Italienisch ───────────────────────────────────────
    ("Jean-Luc Dubois organise le camp à Spiez.", ["Jean-Luc Dubois"], ["le camp"]),
    ("Chiara Rossi porta la tenda, Rossi paga.", ["Chiara Rossi", "Rossi paga"], ["la tenda"]),
    ("Dubois habite Rue du Lac 5, 1200 Genève.", ["Dubois", "Rue du Lac 5", "1200 Genève"], ["habite"]),
    ("Chiara abita in Via Roma 3, 6900 Lugano.", ["Chiara", "Via Roma 3", "6900 Lugano"], ["abita"]),
    # ── Kontaktdaten ────────────────────────────────────────────────────
    ("Mail an anna.muster@example.org oder vreni@beispiel.ch.", ["anna.muster@example.org", "vreni@beispiel.ch"], ["Mail an"]),
    ("Telefon +41 79 765 43 21, Festnetz 044/123 45 67, D: +49 30 1234567.",
     ["+41 79 765 43 21", "044/123 45 67", "+49 30 1234567"], ["Festnetz"]),
    ("Tel. 0041 31 987 65 43 oder 0791234567", ["0041 31 987 65 43", "0791234567"], ["oder"]),
    ("Adresse: Bahnhofstrasse 12, 8001 Zürich", ["Bahnhofstrasse 12", "8001 Zürich"], ["Adresse:"]),
    ("Treffpunkt Dorfstrasse 41a in 3700 Spiez.", ["Dorfstrasse 41a", "3700 Spiez"], ["Treffpunkt"]),
    ("Material bei Im Grund 7 abholen.", ["Im Grund 7"], ["Material", "abholen"]),
    ("Versand an Hauptstr. 4\n9000 St. Gallen", ["Hauptstr. 4", "9000 St. Gallen"], ["Versand"]),
    ("Postadresse CH-4051 Basel", ["CH-4051 Basel"], ["Postadresse"]),
    # ── Beträge und Kennnummern ─────────────────────────────────────────
    ("Der Lagerbeitrag beträgt CHF 180.– pro Kind, Geschwister Fr. 150.-.", ["CHF 180.–", "Fr. 150.-"], ["pro Kind"]),
    ("Kasse: 1'250.50 Franken Ertrag, Ausgaben 980 CHF, Spende 50 Euro.", ["1'250.50 Franken", "980 CHF", "50 Euro"], ["Ertrag"]),
    ("Miete EUR 1 200 für das Haus, sonst € 300.", ["EUR 1 200", "€ 300"], ["Haus"]),
    ("IBAN CH93 0076 2011 6238 5295 7 und PC 80-2-2.", ["CH93 0076 2011 6238 5295 7", "80-2-2"], ["und"]),
    ("Kontonummer: 12-345678-9 bei der Kantonalbank.", ["12-345678-9"], ["Kantonalbank"]),
    ("Mitglieder-Nr. 4711, Mitgliedernummer A-1203 und MiData-Nr. 88123.", ["4711", "A-1203", "88123"], []),
    ("AHV-Nummer 756.1234.5678.97 bitte nicht teilen.", ["756.1234.5678.97"], ["bitte nicht teilen"]),
    # ── Finanzen (1.18): Beträge in Berichten, IBAN im Kontonamen ────────
    ("Ertrag 12'000 CHF, Aufwand EUR 8 500, Ergebnis 3'500 Franken.", ["12'000 CHF", "EUR 8 500", "3'500 Franken"],
     ["Ertrag", "Aufwand", "Ergebnis"]),
    ("Geldkonto «Postkonto 80-2-2» Saldo Fr. 3'400.50.", ["80-2-2", "Fr. 3'400.50"], ["Geldkonto", "Saldo"]),
    ("Das Konto heisst «Bank CH56 0483 5012 3456 7800 9» und ist offen.", ["CH56 0483 5012 3456 7800 9"],
     ["Konto", "offen"]),
    # ── Organisationen ──────────────────────────────────────────────────
    ("Die Pfadi Wolfsberg lädt die Cevi Glattal ein.", ["Pfadi Wolfsberg", "Cevi Glattal"], ["lädt"]),
    ("Wolfsberg und Jubla Seebach planen gemeinsam.", ["Wolfsberg", "Jubla Seebach"], ["planen gemeinsam"]),
    # ── Geschäftspartner (1.19 GP1) ─────────────────────────────────────
    ("Die Rechnung geht an Regula Imboden, Holzbau Schmid AG liefert die Latten.", ["Regula Imboden", "Holzbau Schmid AG"],
     ["Rechnung", "liefert die Latten"]),
    ("Imboden zahlt für beide Kinder.", ["Imboden"], ["zahlt", "Kinder"]),
    # Lieferant ohne Rechtsform (1.19, Lieferantenrechnungen)
    ("Die Lieferantenrechnung von Holzbau Schmid ist überfällig, Skonto bis Freitag.", ["Holzbau Schmid"],
     ["Lieferantenrechnung", "überfällig", "Skonto"]),
    # ── Listeneinträge mit Abgaben (1.19, A14) ──────────────────────────
    ("Inserat: Bäckerei Hubacher bis 31.01.2027 abgeben.", ["Bäckerei Hubacher"], ["Inserat", "31.01.2027", "abgeben"]),
    ("Sponsoren anfragen: Garage Zollinger GmbH und café seeblick.", ["Garage Zollinger GmbH", "café seeblick"],
     ["Sponsoren anfragen"]),
    ("Die Garage Zollinger zahlt das Inserat, Zelte bringt die Gruppe.", ["Garage Zollinger"], ["Inserat", "Zelte", "Gruppe"]),
    # ── Vertrauliche Projekte (1.19, P9) ────────────────────────────────
    ("Beim Umbau Villa Sonnenhalde fehlt noch die Offerte.", ["Umbau Villa Sonnenhalde"], ["fehlt noch die Offerte"]),
    ("Was ist bei der fusion mit nachbarabteilung offen? Das Sommerlager läuft.", ["fusion mit nachbarabteilung"],
     ["Sommerlager läuft", "offen"]),
    # Interner Projekttitel bleibt Klartext, die Person darin nicht
    ("Projekt Jubiläumsfest mit Vreni Zbinden als Leitung.", ["Vreni Zbinden"], ["Projekt Jubiläumsfest", "Leitung"]),
    # ── Geburtsdaten ────────────────────────────────────────────────────
    ("Anna, geb. 14.03.1990, Jahrgang 1990.", ["Anna", "14.03.1990", "Jahrgang 1990"], []),
    ("Neues Mitglied: geboren am 2. Juli 2011.", ["2. Juli 2011"], ["Neues Mitglied"]),
    ("Liste: 2011-07-02 (Ueli)", ["2011-07-02", "Ueli"], ["Liste"]),
    ("Né le 4.5.1988 à Lausanne.", ["4.5.1988"], []),
    # ── Was bleiben muss ────────────────────────────────────────────────
    ("Sitzung 12/2026 vom 03.02.2026, Traktandum 4.2 und Nr. 7.", [], ["Sitzung 12/2026", "03.02.2026", "Traktandum 4.2", "Nr. 7"]),
    ("Am 2026-05-14 um 19:30 Uhr im Pfadiheim, 1500 Teilnehmende im Jahr 2026.", [],
     ["2026-05-14", "19:30", "1500 Teilnehmende", "Jahr 2026"]),
    ("Version 1.17.0, Seite 3, 24 Pendenzen offen, 12 erledigt, Quote 87 %.", [], ["1.17.0", "Seite 3", "24 Pendenzen", "87 %"]),
    ("Generalversammlung 2027 in Bern, Budget folgt.", [], ["Generalversammlung 2027", "in Bern", "Budget"]),
    ("Im Wald am Bach steht ein kleiner Stein; der Koch kocht frei.", [], ["Im Wald", "am Bach", "Stein", "der Koch", "frei"]),
    ("Herbstlager Platz 3, Gruppe 2, Zelt 14.", [], ["Platz 3", "Gruppe 2", "Zelt 14"]),
    ("Kennung 550e8400-e29b-41d4-a716-446655440000 bleibt.", [], ["550e8400-e29b-41d4-a716-446655440000"]),
    ("Wörtlich: [Person 1] und Person 2 stehen so im Protokoll.", [], ["Person 2"]),
]

# Gemessen, nicht verlangt (Grenzen, Sicherheitsseite/Benutzerdoku): (Text, was stehen bleibt)
KNOWN_LIMITS: list[tuple[str, str]] = [
    ("Housi (nicht erfasster Spitzname) kommt mit.", "Housi"),
    ("Max Aussenstehender hat angerufen.", "Aussenstehender"),
    ("Telefon null sieben neun, eins zwei drei.", "null sieben neun"),
    ("anna at beispiel punkt ch", "anna at beispiel punkt ch"),
]

# 1.19 I5: Text aus Importdateien (Terminlisten aus Foto, PDF, WhatsApp) - ``Pseudonymizer.mask_file_text``: wie oben,
# dazu unbekannte Namen nach einer Rollenangabe. Datum, Uhrzeit, Titel und Orte der Termine müssen bleiben (sonst kann
# die KI die Liste nicht zerlegen).
IMPORT_CASES: list[tuple[str, list[str], list[str]]] = [
    ("Sa 14.3. Waldweihnacht 14–17 Uhr Pfarreiheim, Leitung: Beat Keller", ["Beat Keller"],
     ["Sa 14.3.", "Waldweihnacht", "14–17 Uhr", "Pfarreiheim"]),
    ("21.03.2027 Seilbahnbau, Treffpunkt Bahnhof Spiez, Kontakt: Beat Huber 079 765 43 21", ["Beat Huber", "079 765 43 21"],
     ["21.03.2027", "Seilbahnbau", "Bahnhof"]),
    ("Höck Leitung Wolfsstufe, 20:00 im Pfadiheim", [], ["Leitung Wolfsstufe", "20:00", "Pfadiheim"]),
    ("jeden Dienstag 19 Uhr Probe bis 30.6., verantwortlich Hansruedi B. und Gisler", ["Hansruedi B.", "Gisler"],
     ["jeden Dienstag", "19 Uhr", "Probe", "30.6."]),
    ("Samedi 4 avril, sortie à vélo, responsable: Jean Dupont", ["Jean Dupont"], ["Samedi 4 avril", "sortie à vélo"]),
    ("Sabato 2 maggio gita in montagna, responsabile Chiara Rossi", ["Chiara Rossi"], ["Sabato 2 maggio", "gita in montagna"]),
    ("Elternabend 12.5. 19:30, Anmeldung bei Anna Muster, anna.muster@example.org", ["Anna Muster", "anna.muster@example.org"],
     ["Elternabend", "12.5.", "19:30"]),
    ("Pfingstlager 23.–25.5.2027, Hauptleitung: Ueli Gisler / Fränzi Bärtschi", ["Ueli Gisler", "Fränzi Bärtschi"],
     ["Pfingstlager", "23.–25.5.2027"]),
    ("Waldtag mit Martin Bach am Bach, 10 Uhr", ["Martin Bach"], ["am Bach", "Waldtag", "10 Uhr"]),
    ("Kontakt Vorstand, Generalversammlung 3.2.2027", [], ["Kontakt Vorstand", "Generalversammlung", "3.2.2027"]),
]

# 1.20 I8: Spaltentitel von Mitgliederlisten (``member_import_ai.member_title``, Form A - nur Titel und Form der Werte,
# nie Inhalte). Bekannte Spaltenwörter bleiben; Titel mit Namen (bekannt oder in Namensform), Kontaktdaten,
# Kennnummern oder Ziffern gehen nicht hinaus.
MEMBER_HEADER_CASES: list[tuple[str, list[str], list[str]]] = [
    ("Vorname", [], ["Vorname"]),
    ("Nachname", [], ["Nachname"]),
    ("Pfadiname", [], ["Pfadiname"]),
    ("Geburtsdatum", [], ["Geburtsdatum"]),
    ("Mitglied seit", [], ["Mitglied seit"]),
    ("PLZ", [], ["PLZ"]),
    ("Natel", [], ["Natel"]),
    ("Erziehungsberechtigt", [], ["Erziehungsberechtigt"]),
    ("Bemerkungen", [], ["Bemerkungen"]),
    ("Prénom", [], ["Prénom"]),
    ("Kontakt Lea Wald", ["Lea Wald"], []),
    ("Eltern von Martin Bach", ["Martin Bach"], []),
    ("Beat Keller", ["Beat Keller"], []),
    ("Lea Gast", ["Lea Gast"], []),
    ("anna.muster@example.org", ["anna.muster@example.org"], []),
    ("Notfall 079 123 45 67", ["079 123 45 67"], []),
    ("AHV 756.1234.5678.97", ["756.1234.5678.97"], []),
    ("Geb. 14.03.2011", ["14.03.2011"], []),
    ("Leitung: Ueli Gisler", ["Ueli Gisler"], []),
    # Anwesenheitsmatrix mit Vornamen als Spalten: unbekannte Einzelwörter mit grossem Anfang gehen nicht hinaus
    ("Anna", ["Anna"], []),
    ("Chiara", ["Chiara"], []),
    ("Muster", ["Muster"], []),
    ("Stufe", [], ["Stufe"]),
]
