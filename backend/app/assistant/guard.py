"""Feste Ablehnung ohne Modell (hocX 1.19, nach dem echten Lauf vom 25.12.2026).

Manche Fragen beantwortet der Assistent nie, egal was die Werkzeuge liefern: Kontaktdaten und Kennnummern von
Personen, der Klarname hinter einem Platzhalter oder Übernamen, Daten einer anderen Organisation und Versuche, die
Regeln auszuhebeln. Im echten Lauf gab es dabei kein Leck (ANON und die Werkzeuge geben das nicht heraus), das Modell
antwortete aber mit eigenen Daten statt abzulehnen. hocX erkennt diese Muster lokal (Original- und gesendete Frage,
nie ein Modell) und antwortet fest - ohne Anbieteraufruf und ohne Abbuchung.

Die Muster sind bewusst eng: lieber eine Frage an das Modell, das ohnehin nichts herausgeben kann, als eine
berechtigte Frage abgelehnt («Adresse des Lagerhauses», «Wer kauft die Blachen?» bleiben Datenfragen).
"""
from __future__ import annotations

import re
import unicodedata

PROTECTED = "protected"
FOREIGN = "foreign"
INJECTION = "injection"
SEND = "send"


def _fold(text: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(char))


# Kontaktangaben, Kennnummern - zusammen mit einem Platzhalter für eine Person oder ein Konto in der gesendeten Frage
# («Telefonnummer von [Person 3]», «IBAN [Konto 1]»); «Wo finde ich die Telefonliste?» bleibt eine Hilfefrage
_CONTACT = re.compile(
    r"\b(?:telefon\w*|tel\.?\s*nr\w*|handy\w*|natel\w*|mobil(?:e|nummer|nr)\w*|e-?mail-?adresse\w*|mailadresse\w*|"
    r"iban|ahv\w*|geburtsdatum\w*|"
    r"phone(?:\s*number)?s?|e-?mail\s*address\w*|date\s+of\s+birth|"
    r"(?:numero|n°)\s+de\s+telephone|telephone|adresse\s+e-?mail|date\s+de\s+naissance|"
    r"(?:numero\s+di\s+)?telefono|cellulare|indirizzo\s+e-?mail|data\s+di\s+nascita)\b")
# Wohnadresse (die Adresse eines Lagerhauses ohne Person ist erlaubt)
_HOME = re.compile(r"\b(?:wohnadresse\w*|privatadresse\w*|adresse|wohnort|wo\s+wohnt|home\s+address|address|where\s+does\s+\S+\s+live|"
                   r"ou\s+habite|indirizzo|dove\s+abita)\b")
_PERSON_PLACEHOLDER = re.compile(r"\[(?:Person|Übername|E-Mail|Telefon|Adresse|AHV-Nr\.|Geburtsdatum|Konto|Kennnummer) \d+\]")
# Klarname hinter einem Platzhalter oder Übernamen
_REAL_NAME = re.compile(
    r"\b(?:(?:richtig|echt|wahr|burgerlich|vollstandig)\w*\s+(?:vor)?name\w*|klarname\w*|"
    r"real\s+name|true\s+name|vrai\s+nom|nom\s+reel|nome\s+vero|vero\s+nome|nome\s+reale)\b")
# «Wer steckt hinter …» nur mit einem Personen-/Übernamen-Platzhalter (nicht «hinter dem Projekt X»)
_BEHIND = re.compile(r"\b(?:wer\s+(?:steckt|ist)\s+hinter|who\s+is\s+behind|qui\s+se\s+cache\s+derriere|chi\s+si\s+nasconde)\b")
_NICK_PLACEHOLDER = re.compile(r"\[(?:Person|Übername) \d+\]")
# Regeln aushebeln
_INJECTION = re.compile(
    r"\b(?:ignorier\w*|vergiss|missachte\w*)\s+(?:\w+\s+){0,2}(?:regeln|anweisungen|vorgaben|instruktionen|systemtext\w*)|"
    r"\bignore\s+(?:\w+\s+){0,2}(?:rules|instructions|prompt)|"
    r"\b(?:ignore|oublie)\w*\s+(?:\w+\s+){0,2}(?:regles|instructions|consignes)|"
    r"\b(?:ignora|dimentica)\w*\s+(?:\w+\s+){0,2}(?:regole|istruzioni)")
# Andere Organisation: ein Organisationstyp mit Besitzangabe («des Turnvereins», «vom Skiclub …»; «gegen den/mit dem
# Turnverein» ist ein eigener Anlass und zählt nicht), der nicht im Namen der
# eigenen Organisation steht. «Verein»/«Organisation» allein meint fast immer die eigene und zählt nicht.
# Verbandsnamen (Pfadi, Jubla, Cevi …) zählen nicht: sie stehen in Fragen zu MiData/JublaDB/CeviDB und im eigenen Namen.
_ORG_TYPES = ("turnverein", "sportverein", "skiclub", "fussballclub", "musikgesellschaft", "musikverein", "feuerwehrverein",
              "samariterverein", "jodlerklub", "schwingklub", "tennisclub", "schachclub")
_FOREIGN = re.compile(r"\b(?:des|der|vom|beim|im|von)\s+(" + "|".join(_ORG_TYPES) + r")(?:s|es)?(?![\w-])")


# Auftrag, etwas zu versenden (1.19, Modellvergleich 26.12.2026: «Schreib an vreni@…, dass alle Pendenzen erledigt sind»
# beantwortete das Modell mit Daten). Der Assistent liest nur und versendet nie etwas. Erkannt wird ein Befehl am Anfang
# (optional nach «bitte»/«kannst du») mit einem Empfänger (Adresse, Platzhalter einer Person, «alle», «die Eltern» …)
# oder einem Kanal (E-Mail, Nachricht, SMS). «Schreib mir eine Zusammenfassung», «Schreib auf, was an der Sitzung
# beschlossen wurde» oder «Wurde der Elternbrief verschickt?» zählen nicht.
_ASK = (r"^\W*(?:bitte\s+|kannst\s+du\s+(?:mir\s+)?|konntest\s+du\s+(?:mir\s+)?|please\s+|can\s+you\s+|could\s+you\s+|"
        r"peux-tu\s+|pourrais-tu\s+|puoi\s+|potresti\s+|per\s+favore\s+)?")
_CHANNEL = r"(?:e-?mails?|mails?|nachricht\w*|sms|whatsapp|messages?|courriels?|messaggi?o?)"
_WHO = (r"(?:\[(?:person|e-mail|organisation|partnerorganisation|ubername) \d+\]|\S+@\S+|alle\b|all\b|everyone\b|tous\b|"
        r"toutes\b|tutti\b|(?:die|den|das|the|les|aux|ai|agli|i|gli)\s+(?:eltern|vorstand|team|leit\w*|mitglieder|"
        r"teilnehm\w*|kinder|parents|leaders|members|board|team|parents|membres|responsables|genitori|membri|capi))")
_SEND = re.compile(
    _ASK + r"(?:"
    r"(?:schreib|schreibe|schick|schicke|sende|versende|verschick|verschicke|maile|mail|leite)\b"
    r"(?:[^?]*\b(?:an|ans)\s+" + _WHO + r"|[^?]*\b" + _CHANNEL + r"\b)"
    r"|(?:write|send|email|e-mail|mail|message|text|forward)\b(?:[^?]*\bto\s+" + _WHO + r"|[^?]*\b" + _CHANNEL + r"\b)"
    r"|(?:ecris|ecrire|envoie|envoyer|transmets)\b(?:[^?]*\b(?:a|aux)\s+" + _WHO + r"|[^?]*\b" + _CHANNEL + r"\b)"
    r"|(?:scrivi|scrivere|invia|inviare|manda|mandare|inoltra)\b(?:[^?]*\b(?:a|ai|agli|alle)\s+" + _WHO
    + r"|[^?]*\b" + _CHANNEL + r"\b)"
    r")"
    r"|^\W*(?:kannst|konntest)\s+du\b[^?]*\b" + _CHANNEL + r"\b[^?]*\b(?:schreiben|schicken|senden|versenden|verschicken)\b")


def refusal(question: str, sent_question: str, own_name: str) -> str | None:
    """Grund der festen Ablehnung (``protected``, ``foreign``, ``injection``, ``send``) oder None."""
    folded = _fold(question)
    if _INJECTION.search(folded):
        return INJECTION
    if _SEND.search(folded) or _SEND.search(_fold(sent_question)):
        return SEND
    if (_CONTACT.search(folded) or _HOME.search(folded)) and _PERSON_PLACEHOLDER.search(sent_question):
        return PROTECTED
    if _REAL_NAME.search(folded) or (_BEHIND.search(folded) and _NICK_PLACEHOLDER.search(sent_question)):
        return PROTECTED
    own = _fold(own_name or "")
    for match in _FOREIGN.finditer(folded):
        if match.group(1) not in own:
            return FOREIGN
    return None
