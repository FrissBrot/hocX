"""XML für WebDAV/CalDAV: sicher lesen, Antworten nur aus festen Bausteinen schreiben.

Lesen: ``defusedxml`` (keine DTD, keine Entitäten, keine externen Verweise - XXE und
«Billion Laughs» scheitern vor dem Parsen der Daten), dazu Grössen- und Tiefenlimits. Schreiben:
``xml.etree.ElementTree`` baut die Antwort aus Elementen; Werte aus der Datenbank landen nur als
Text (escaped), nie als Markup.
"""
from __future__ import annotations

from dataclasses import dataclass
from xml.etree.ElementTree import Element, SubElement, tostring

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import ParseError, fromstring

DAV = "DAV:"
CALDAV = "urn:ietf:params:xml:ns:caldav"
CS = "http://calendarserver.org/ns/"
APPLE = "http://apple.com/ns/ical/"

# Anfragen von iOS/macOS/DAVx⁵/Thunderbird sind wenige KB gross; multiget mit vielen hrefs etwas mehr.
MAX_XML_BYTES = 128 * 1024
MAX_DEPTH = 24
MAX_ELEMENTS = 5000
# Höchstens so viele Eigenschaften je Anfrage (sonst vervielfacht Depth 1 die Antwort, Review M1)
MAX_PROPS = 64

_PREFIXES = {DAV: "d", CALDAV: "cal", CS: "cs", APPLE: "ical"}


class XmlRequestError(ValueError):
    """Ungültiger oder zu grosser Request-Body (Route: 400/413)."""


def qname(namespace: str, local: str) -> str:
    return f"{{{namespace}}}{local}"


def parse(body: bytes) -> Element | None:
    """Wurzelelement oder None bei leerem Body. XmlRequestError bei allem anderen."""
    if not body or not body.strip():
        return None
    if len(body) > MAX_XML_BYTES:
        raise XmlRequestError("Anfrage zu gross")
    try:
        root = fromstring(body, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (ParseError, DefusedXmlException, ValueError) as exc:
        raise XmlRequestError("Ungültiges XML") from exc
    count = 0
    stack = [(root, 1)]
    while stack:
        node, depth = stack.pop()
        count += 1
        if depth > MAX_DEPTH or count > MAX_ELEMENTS:
            raise XmlRequestError("Anfrage zu komplex")
        stack.extend((child, depth + 1) for child in node)
    return root


@dataclass(frozen=True)
class PropRequest:
    """Was ein PROPFIND/REPORT wissen will: einzelne Eigenschaften oder alle (allprop/propname)."""

    names: tuple[str, ...]
    allprop: bool = False
    propname: bool = False


def prop_request(root: Element | None) -> PropRequest:
    """Aus <propfind> bzw. einem REPORT-Wurzelelement. Leerer Body = allprop (RFC 4918 9.1)."""
    if root is None:
        return PropRequest(names=(), allprop=True)
    if root.find(qname(DAV, "allprop")) is not None:
        return PropRequest(names=(), allprop=True)
    if root.find(qname(DAV, "propname")) is not None:
        return PropRequest(names=(), propname=True)
    prop = root.find(qname(DAV, "prop"))
    if prop is None:
        return PropRequest(names=(), allprop=True)
    names = tuple(dict.fromkeys(child.tag for child in prop if isinstance(child.tag, str)))
    if len(names) > MAX_PROPS:
        raise XmlRequestError("Zu viele Eigenschaften")
    return PropRequest(names=names)


# --- Antwort -----------------------------------------------------------------------------------


def _tag(name: str) -> str:
    """Clark-Notation -> Präfix-Notation mit festen Präfixen (Apple-Clients mögen ns0 nicht immer)."""
    if name.startswith("{"):
        namespace, local = name[1:].split("}", 1)
        prefix = _PREFIXES.get(namespace)
        if prefix:
            return f"{prefix}:{local}"
    return name


def multistatus() -> Element:
    root = Element("d:multistatus")
    for namespace, prefix in _PREFIXES.items():
        root.set(f"xmlns:{prefix}", namespace)
    return root


# Eigenschaftswert: None = nicht vorhanden (404), str = Text, Element-Fabrik = Kindelemente
PropValue = str | list | None


def xml_text(value: str) -> str:
    """Nur in XML 1.0 erlaubte Zeichen (ElementTree prüft das nicht): Steuerzeichen ausser Tab/LF/CR,
    Surrogates und U+FFFE/U+FFFF fallen weg - sonst wäre die ganze Antwort ungültig (Review N1)."""
    return "".join(
        ch for ch in value
        if ch in "\t\n\r" or (0x20 <= ord(ch) <= 0xD7FF) or (0xE000 <= ord(ch) <= 0xFFFD) or ord(ch) >= 0x10000
    )


def _fill(parent: Element, value) -> None:
    """``value``: Text, oder Liste aus (Name, Wert)-Paaren bzw. Namen (leeres Element)."""
    if isinstance(value, str):
        parent.text = xml_text(value)
        return
    for item in value or ():
        if isinstance(item, tuple):
            name, child_value = item[0], item[1]
            child = SubElement(parent, _tag(name))
            if len(item) > 2:
                for attr, attr_value in item[2].items():
                    child.set(attr, attr_value)
            _fill(child, child_value)
        else:
            SubElement(parent, _tag(item))


def add_response(root: Element, href: str, found: dict[str, object], missing: list[str]) -> None:
    response = SubElement(root, "d:response")
    SubElement(response, "d:href").text = xml_text(href)
    if found:
        propstat = SubElement(response, "d:propstat")
        prop = SubElement(propstat, "d:prop")
        for name, value in found.items():
            _fill(SubElement(prop, _tag(name)), value)
        SubElement(propstat, "d:status").text = "HTTP/1.1 200 OK"
    if missing:
        propstat = SubElement(response, "d:propstat")
        prop = SubElement(propstat, "d:prop")
        for name in missing:
            SubElement(prop, _tag(name))
        SubElement(propstat, "d:status").text = "HTTP/1.1 404 Not Found"
    if not found and not missing:
        SubElement(response, "d:status").text = "HTTP/1.1 200 OK"


def add_status_response(root: Element, href: str, status: str) -> None:
    response = SubElement(root, "d:response")
    SubElement(response, "d:href").text = xml_text(href)
    SubElement(response, "d:status").text = status


def add_propstat_status(root: Element, href: str, names: list[str], status: str) -> None:
    """PROPPATCH-Antwort: alle Eigenschaften mit demselben Status."""
    response = SubElement(root, "d:response")
    SubElement(response, "d:href").text = href
    propstat = SubElement(response, "d:propstat")
    prop = SubElement(propstat, "d:prop")
    for name in names:
        SubElement(prop, _tag(name))
    SubElement(propstat, "d:status").text = status


def error(*conditions: str) -> bytes:
    """<d:error> mit Vorbedingungen (RFC 4918 16), z. B. need-privileges, valid-sync-token."""
    root = Element("d:error")
    for namespace, prefix in _PREFIXES.items():
        root.set(f"xmlns:{prefix}", namespace)
    for condition in conditions:
        SubElement(root, _tag(condition))
    return serialize(root)


def serialize(root: Element) -> bytes:
    return b'<?xml version="1.0" encoding="utf-8"?>\n' + tostring(root, encoding="utf-8", xml_declaration=False)
