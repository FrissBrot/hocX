// Nackte Links in Klartext erkennen - gleiche Regeln wie backend/app/documents/richtext.py
// (find_links): http(s)-URLs, «www.»-Adressen und E-Mail-Adressen; Satzzeichen am Ende gehören
// nicht dazu, eine schliessende Klammer nur, wenn sie eine öffnende im Link schliesst.

export type FoundLink = { from: number; to: number; href: string };

// Lokaler Teil höchstens 64 Zeichen (RFC 5321): unbegrenzt suchte die Regex ab jedem Wortanfang bis ans
// Textende nach dem «@» (quadratisch, hängt den Tab bei langen Texten wie «a.a.a.…»).
const AUTOLINK = /(\b(?:https?:\/\/|www\.)[^\s<>"]+)|(\b[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b)/g;
const TRAILING = ".,;:!?'\"»«";

function trimLink(candidate: string): string {
  // Linear: Ende per Index verschieben und die Klammern einmal zählen (nicht je Zeichen neu)
  let end = candidate.length;
  let opening = 0;
  let closing = 0;
  for (const char of candidate) {
    if (char === "(") opening += 1;
    else if (char === ")") closing += 1;
  }
  while (end > 0) {
    const last = candidate[end - 1];
    if (TRAILING.includes(last)) {
      end -= 1;
    } else if (last === ")" && closing > opening) {
      closing -= 1;
      end -= 1;
    } else {
      break;
    }
  }
  return candidate.slice(0, end);
}

export function findLinks(text: string): FoundLink[] {
  const links: FoundLink[] = [];
  for (const match of text.matchAll(AUTOLINK)) {
    const start = match.index ?? 0;
    if (match[1]) {
      const value = trimLink(match[1]);
      if (value.length <= "www.".length) continue;
      const href = /^https?:\/\//i.test(value) ? value : `https://${value}`;
      links.push({ from: start, to: start + value.length, href });
    } else if (match[2]) {
      links.push({ from: start, to: start + match[2].length, href: `mailto:${match[2]}` });
    }
  }
  return links;
}
