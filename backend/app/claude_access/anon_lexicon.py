"""Wortlisten der Pseudonymisierung (hocX 1.17, Paket ANON) - fest im Code, nie aus Organisationsdaten.

- ``COMMON_WORD_NAMES``: Namen (Nach- und Vornamen), die auch gewöhnliche Wörter sind («Bach», «Wald»,
  «Frei», «Koch»). Steht ein solcher Namensteil **allein** (nicht als ganzer Name), ersetzt ANON ihn
  nicht, wenn er klein geschrieben ist («frei», «koch») oder ein Artikel davor steht, auch mit einem
  klein geschriebenen Wort dazwischen («im Wald», «am Bach», «ein kleiner Stein»). Ein ganzer Name («Lea Wald») wird immer ersetzt.
- ``ARTICLES``: Artikel, nach denen ein solcher Namensteil als Wort gilt (de/fr/it). Mundart-Artikel
  vor Namen («dr Ueli», «s Vreni», «am Vreni») stehen bewusst nicht darin.
- ``SWISS_TOWNS``: grössere Orte der Schweiz (gefaltet: klein, ohne Akzente). Eine vierstellige Zahl vor
  einem dieser Orte gilt als PLZ/Ort; sonst nur mit Länderkürzel («CH-») oder als eigene Adresszeile.
  Orte aus hocX (Kontaktdaten, Organisationsadresse) kommen je Frage dazu.
- ``ORG_GENERIC_WORDS``: Gattungswörter in Organisationsnamen («Pfadi», «Verein»); ohne sie bleibt der
  unterscheidende Teil («Wolfsberg» aus «Pfadi Wolfsberg») als eigener Suchbegriff.
"""
from __future__ import annotations

COMMON_WORD_NAMES: frozenset[str] = frozenset({
    # Nachnamen, die Wörter sind
    "bach", "wald", "berg", "stein", "fuchs", "wolf", "vogel", "fischer", "muller", "koch", "weber", "keller", "graf",
    "kaiser", "konig", "bauer", "frei", "klein", "lang", "kurz", "gross", "jung", "alt", "hahn", "rose", "sommer",
    "winter", "ritter", "roth", "schwarz", "weiss", "braun", "blum", "baum", "buch", "feld", "hof", "moos", "ried",
    "rain", "zimmermann", "schneider", "schreiber", "wagner", "becker", "schmid", "schmied", "meister", "brunner",
    "egli", "hase", "haas", "storch", "falk", "adler", "spiess", "kuhn", "lamm", "ochs", "hirt", "hirsch", "rebe",
    "sonne", "mond", "stern", "engel", "teufel", "segen", "gut", "guth", "brand", "wirth", "wirt", "furrer", "senn",
    "vogt", "richter", "herzog", "schaller", "glaser", "maurer", "gerber", "binder", "dreher", "jager", "pfister",
    "hafner", "kessler", "kramer", "metzger", "muller", "sigrist", "wyss", "rot", "grun", "blau", "matter", "bieri",
    "eicher", "linde", "busch", "grund", "hug", "heim", "haus", "thal", "tal", "see", "brugger", "zingg", "staub",
    "blatter", "lehmann", "bucher", "frey", "schnee", "regen", "hagel", "wind", "sturm", "nebel", "eis", "feuer",
    "hammer", "nagel", "seiler", "dach", "turm", "tor", "bruck", "brucke", "mauer", "mathys", "hasler", "kunz",
    # Vornamen, die Wörter sind
    "mai", "mark", "frank", "kai", "hope", "faith", "rosa", "flora", "heide", "gloria", "lilie", "iris", "jasmin",
    "linda", "nina", "paris", "florence", "august", "april", "june", "summer", "dean", "will", "grace", "max",
    "olive", "amber", "ruby", "ivy", "bill", "art", "pierre", "rene", "rené", "charme", "constance",
})

ARTICLES: frozenset[str] = frozenset({
    # de: Artikel, mit Artikel verschmolzene Präpositionen, Pronomen vor Nomen (keine blossen
    # Präpositionen: «von Bach», «mit Wald» meinen meist die Person)
    "der", "die", "das", "den", "dem", "des", "ein", "eine", "einen", "einem", "einer", "eines", "im", "am", "vom",
    "zum", "zur", "beim", "ins", "ans", "aufs", "übers", "unterm", "kein", "keine", "keinen", "keinem", "jeder", "jede",
    "jedes", "jeden", "dieser", "diese", "dieses", "diesen", "diesem", "mein", "meine", "meinen", "dein", "deine",
    "unser", "unsere", "unseren", "euer", "eure", "welcher", "welche", "welches",
    # fr
    "le", "la", "les", "un", "une", "du", "au", "aux", "ce", "cette", "mon", "ma", "notre",
    # it
    "il", "lo", "gli", "uno", "del", "della", "dello", "al", "alla", "nel", "nella", "sul", "dal", "questo", "questa",
})

SWISS_TOWNS: frozenset[str] = frozenset({
    "zurich", "geneve", "genf", "basel", "bern", "lausanne", "winterthur", "luzern", "lucerne", "st. gallen", "lugano",
    "biel", "bienne", "thun", "koniz", "fribourg", "freiburg", "schaffhausen", "chur", "vernier", "uster", "sion",
    "sitten", "neuchatel", "neuenburg", "lancy", "emmen", "yverdon-les-bains", "yverdon", "zug", "kriens", "rapperswil-jona",
    "rapperswil", "dubendorf", "dietikon", "montreux", "frauenfeld", "wetzikon", "baar", "riehen", "meyrin", "carouge",
    "wadenswil", "allschwil", "renens", "jona", "kreuzlingen", "aarau", "horgen", "bulach", "reinach", "wettingen",
    "kloten", "nyon", "vevey", "bellinzona", "baden", "olten", "solothurn", "grenchen", "burgdorf", "langenthal",
    "wil", "gossau", "herisau", "appenzell", "glarus", "sarnen", "stans", "altdorf", "schwyz", "liestal", "delemont",
    "delsberg", "locarno", "mendrisio", "chiasso", "martigny", "monthey", "sierre", "siders", "brig", "visp", "zermatt",
    "davos", "arosa", "st. moritz", "pontresina", "ilanz", "landquart", "buchs", "sargans", "rorschach", "arbon",
    "amriswil", "weinfelden", "romanshorn", "wohlen", "brugg", "lenzburg", "zofingen", "rheinfelden", "muttenz",
    "pratteln", "binningen", "munchenstein", "oftringen", "spreitenbach", "schlieren", "adliswil", "thalwil",
    "kusnacht", "meilen", "stafa", "mannedorf", "affoltern", "opfikon", "wallisellen", "volketswil", "illnau-effretikon",
    "effretikon", "regensdorf", "zollikon", "pfaffikon", "einsiedeln", "goldau", "arth", "cham", "steinhausen",
    "hunenberg", "horw", "ebikon", "sursee", "hochdorf", "willisau", "spiez", "interlaken", "frutigen", "langnau",
    "worb", "munsingen", "ostermundigen", "ittigen", "zollikofen", "lyss", "aarberg", "ins", "murten", "morat",
    "bulle", "estavayer-le-lac", "payerne", "morges", "gland", "rolle", "pully", "prilly", "ecublens", "bussigny",
    "le mont-sur-lausanne", "epalinges", "la chaux-de-fonds", "le locle", "porrentruy", "moutier", "tavannes",
    "vaduz", "schaan", "balzers", "triesen", "eschen", "mauren", "uznach", "wattwil", "flawil", "uzwil", "wil sg",
    "frick", "laufenburg", "zurzach", "bad zurzach", "bad ragaz", "neuhausen", "stein am rhein", "diessenhofen",
})

ORG_GENERIC_WORDS: frozenset[str] = frozenset({
    "pfadi", "pfadfinder", "pfadfinderinnen", "abteilung", "verein", "club", "klub", "cevi", "jubla", "jungwacht",
    "blauring", "fc", "sc", "hc", "tv", "stv", "turnverein", "damenturnverein", "musikgesellschaft", "musikverein",
    "chor", "gemischter", "männerchor", "frauenchor", "jodlerklub", "feuerwehr", "samariterverein", "genossenschaft",
    "stiftung", "gemeinde", "kirchgemeinde", "schule", "lager", "group", "groupe", "gruppo", "société", "societa",
    "association", "associazione", "e.v.", "ev", "gmbh", "ag", "sa", "der", "die", "das", "de", "la", "le", "du",
    # Fund der Evaluation 1.17: «Lagerreglement des Jugendvereins Chäsloch» liess den Namen stehen
    "jugendverein", "jugendgruppe", "sportverein", "skiclub", "veloclub", "tennisclub", "fussballclub", "quartierverein",
    "elternverein", "kulturverein", "trachtengruppe", "theatergruppe", "unihockeyclub", "handballclub", "volleyballclub",
})
