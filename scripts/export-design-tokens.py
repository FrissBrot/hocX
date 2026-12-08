#!/usr/bin/env python3
"""Exportiert die Design-Tokens aus design/tokens.css als tokens.json (Format des Designsystems «hocX 2.0»).

    python3 scripts/export-design-tokens.py <ausgabe.json>            # tokens.json schreiben
    python3 scripts/export-design-tokens.py --diff <soll.json>        # Abweichungen Code <-> Soll zeigen (Exit 1 bei Abweichung)
    python3 scripts/export-design-tokens.py --check                   # jedes Token in tokens.css ist exportiert oder bewusst ausgenommen

Einmal erfassen: die WERTE stehen nur in design/tokens.css. Struktur, Gruppen, Verwendungstexte und Schriftstile,
die sich nicht aus CSS ableiten lassen, stehen in design/tokens-meta.json (gleiche Form wie die Ausgabe, ohne
`value`). Neues Token: in tokens.css (Hell und Dunkel) ergaenzen UND in tokens-meta.json in die passende Gruppe
mit Verwendungstext aufnehmen; `--check` meldet vergessene Tokens (laeuft in der CI).

Die Ausgabe gehoert nicht ins Repo (das Designsystem liegt ausserhalb); der Test scripts/tests/test_design_tokens.py
prueft Export und Kontrast.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOKENS_CSS = ROOT / "design/tokens.css"
META_JSON = ROOT / "design/tokens-meta.json"

# Gruppen mit Einzelwerten (Hell/Dunkel nur bei Farben und Schatten)
SIMPLE_GROUPS = ("leading", "spacing", "radius", "size", "zIndex")
THEMED_GROUPS = ("shadow",)

# Tokens in tokens.css, die bewusst nicht im Designsystem-Export stehen
NOT_EXPORTED = {
    "text-xs", "text-sm", "text-base", "text-md", "text-lg", "text-xl", "text-2xl", "text-3xl",  # als type.styles
    "font-mono", "font-serif",  # als type.families
    "dur-fast", "dur-base", "dur-slow", "ease-out",  # Bewegung: Regel im README, kein Token-Format
    "touch-target",  # nur Smartphone-Regel
    "focus-ring",  # Regel im README (Ring aus accent)
}


def strip_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def block(css: str, selector: str) -> str:
    """Inhalt des ersten Blocks `selector { ... }` (ohne verschachtelte Klammern)."""
    m = re.search(re.escape(selector) + r"\s*\{([^{}]*)\}", css)
    return m.group(1) if m else ""


def declarations(body: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for m in re.finditer(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", body):
        out[m.group(1)[2:]] = re.sub(r"\s+", " ", m.group(2).strip())
    return out


def parse_css(path: Path = TOKENS_CSS) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    css = strip_comments(path.read_text())
    light = declarations(block(css, ":root"))
    dark = declarations(block(css, '[data-theme="dark"]'))
    # Fallback-Block fuer «ohne JS»: muss dieselben Dunkel-Werte haben (Konsistenzpruefung in --check)
    media = re.search(r"@media \(prefers-color-scheme: dark\)\s*\{\s*:root:not\(\[data-theme\]\)\s*\{([^{}]*)\}", css)
    dark_media = declarations(media.group(1)) if media else {}
    return light, dark, dark_media


def resolve(value: str) -> str:
    """`var(--x, fallback)` -> fallback (next/font-Variable mit Schriftname als Rueckfall)."""
    m = re.fullmatch(r"var\(--[a-z0-9-]+,\s*(.+?)\)(.*)", value)
    if m:
        return f"{m.group(1)}{m.group(2)}"
    return value


def ref_or_value(value: str) -> tuple[bool, str]:
    m = re.fullmatch(r"var\(--([a-z0-9-]+)\)", value)
    if m:
        return True, "{" + m.group(1) + "}"
    return False, value


def number(value: str):
    try:
        f = float(value)
    except ValueError:
        return value
    return int(f) if f.is_integer() else f


def current_ref() -> str:
    try:
        sha = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip()
        branch = subprocess.check_output(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unbekannt"
    return f"{branch}@{sha}"


def build() -> tuple[dict, list[str]]:
    light, dark, _ = parse_css()
    meta = json.loads(META_JSON.read_text())
    problems: list[str] = []
    out = json.loads(json.dumps(meta))  # tiefe Kopie

    def need(name: str, group: str) -> str | None:
        if name not in light:
            problems.append(f"{group}: Token --{name} steht in tokens-meta.json, fehlt aber in design/tokens.css")
            return None
        return light[name]

    for token in out["color"]["tokens"]:
        name = token["name"]
        lv = need(name, "color")
        if lv is None:
            continue
        is_ref, lval = ref_or_value(lv)
        if name in dark:
            _, dval = ref_or_value(dark[name])
            token["value"] = {"light": lval, "dark": dval}
        elif is_ref:
            token["value"] = {"light": lval}  # folgt dem referenzierten Token in beiden Themes
        else:
            token["value"] = {"light": lval, "dark": lval}
    for group in THEMED_GROUPS:
        for token in out[group]["tokens"]:
            lv = need(token["name"], group)
            if lv is None:
                continue
            token["value"] = {"light": lv, "dark": dark.get(token["name"], lv)}
    for group in SIMPLE_GROUPS:
        for token in out[group]["tokens"]:
            lv = need(token["name"], group)
            if lv is None:
                continue
            token["value"] = number(lv) if group == "leading" else lv
    # Schriftfamilien: serif/mono aus tokens.css, inter ist in tokens-meta.json festgelegt (kommt aus next/font)
    families = out["type"]["families"]
    for key, css_name in (("serif", "font-serif"), ("mono", "font-mono")):
        if css_name in light:
            families[key] = resolve(light[css_name])
        else:
            problems.append(f"type.families.{key}: --{css_name} fehlt in design/tokens.css")
    # Schriftgroessen der Textstile aus den --text-*-Tokens
    for group in out["type"]["groups"]:
        for style in group["styles"]:
            if style["name"] in light and style["name"].startswith("text-"):
                size = light[style["name"]]
                if style.get("fontSize") != size:
                    style["fontSize"] = size
    # Komponenten: nur vorhandene Dateien
    comps = out["meta"].get("components", {})
    for name, rel in list(comps.items()):
        if not (ROOT / rel).exists():
            problems.append(f"components.{name}: {rel} existiert nicht")
            comps.pop(name)
    out["meta"]["ref"] = current_ref()
    # Reihenfolge wie die Vorlage: meta zuerst, ref nach repo
    m = out["meta"]
    ordered = {k: m[k] for k in ("source", "repo", "ref") if k in m}
    ordered.update({k: v for k, v in m.items() if k not in ordered})
    out["meta"] = ordered
    return out, problems


def unexported(meta: dict) -> list[str]:
    """Tokens aus tokens.css, die weder im Export noch in NOT_EXPORTED stehen."""
    light, _, _ = parse_css()
    known = {t["name"] for t in meta["color"]["tokens"]}
    for group in THEMED_GROUPS + SIMPLE_GROUPS:
        known |= {t["name"] for t in meta[group]["tokens"]}
    return sorted(set(light) - known - NOT_EXPORTED)


def media_consistency() -> list[str]:
    _, dark, dark_media = parse_css()
    problems = []
    for name in sorted(set(dark) | set(dark_media)):
        if dark.get(name) != dark_media.get(name):
            problems.append(f"Dunkel-Fallback (prefers-color-scheme) weicht ab: --{name}: {dark.get(name)!r} vs {dark_media.get(name)!r}")
    return problems


def flatten(data: dict) -> dict[str, object]:
    flat: dict[str, object] = {}
    for token in data["color"]["tokens"]:
        flat[f"color.{token['name']}"] = token.get("value")
    for group in THEMED_GROUPS + SIMPLE_GROUPS:
        for token in data[group]["tokens"]:
            flat[f"{group}.{token['name']}"] = token.get("value")
    for key, value in data["type"]["families"].items():
        flat[f"type.families.{key}"] = value
    for group in data["type"]["groups"]:
        for style in group["styles"]:
            flat[f"type.style.{style['name']}"] = {k: v for k, v in style.items() if k not in ("usage", "sample")}
    for name in data["meta"].get("components", {}):
        flat[f"component.{name}"] = data["meta"]["components"][name]
    return flat


def diff(code: dict, soll: dict) -> list[str]:
    a, b = flatten(code), flatten(soll)
    lines = []
    for key in sorted(set(a) | set(b)):
        if key not in a:
            lines.append(f"fehlt im Code:  {key} = {json.dumps(b[key], ensure_ascii=False)}")
        elif key not in b:
            lines.append(f"fehlt im Soll:  {key} = {json.dumps(a[key], ensure_ascii=False)}")
        elif a[key] != b[key]:
            lines.append(f"abweichend:     {key}\n    Code: {json.dumps(a[key], ensure_ascii=False)}\n    Soll: {json.dumps(b[key], ensure_ascii=False)}")
    return lines


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("output", nargs="?", help="Zieldatei fuer tokens.json")
    ap.add_argument("--diff", metavar="SOLL_JSON", help="Code gegen eine Soll-tokens.json vergleichen")
    ap.add_argument("--check", action="store_true", help="Vollstaendigkeit pruefen (CI)")
    args = ap.parse_args()

    data, problems = build()
    if args.check:
        problems += [f"Token --{n} steht in tokens.css, aber nicht in tokens-meta.json (und nicht in NOT_EXPORTED)" for n in unexported(json.loads(META_JSON.read_text()))]
        problems += media_consistency()
        for p in problems:
            print(p, file=sys.stderr)
        print("Design-Tokens-Export: ok" if not problems else f"{len(problems)} Problem(e)")
        return 1 if problems else 0
    if problems:
        for p in problems:
            print(p, file=sys.stderr)
        return 1
    if args.diff:
        soll = json.loads(Path(args.diff).read_text())
        lines = diff(data, soll)
        for line in lines:
            print(line)
        print(f"Unterschied Code <-> Soll: {len(lines)}")
        return 1 if lines else 0
    if not args.output:
        ap.error("Ausgabepfad oder --diff/--check angeben")
    Path(args.output).write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    print(f"geschrieben: {args.output} ({data['meta']['ref']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
