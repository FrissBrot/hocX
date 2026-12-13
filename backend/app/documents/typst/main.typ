// Einstieg jedes Compiles. Liest /document.json (vom Layout-Compiler erzeugt, siehe
// compiler.py) und setzt Seiten, Seitenvorlagen (Kopf, Fuss, Hintergrund), Titelseite und die
// Inhaltssegmente. Gestaltung kommt ausschliesslich aus den Daten (Brand-Profil, Vorlage).

#import "theme.typ": box-mark, make-ctx, node-mark
#import "layout.typ": render-marked, render-node, render-nodes, verify-block
#import "lib/core.typ": restriction-note

#let doc = json("/document.json")
#let ctx = make-ctx(doc)
#let brand = doc.brand
#let t = brand.typography

#let mm-list(values) = (top: values.at(0) * 1mm, right: values.at(1) * 1mm, bottom: values.at(2) * 1mm, left: values.at(3) * 1mm)

// Eigenes Briefpapier (brand.stationery, brand_service.resolve_brand): Bild für Seite 1 bzw. die
// Folgeseiten ganzseitig unter allem anderen, eigener Satzspiegel, Kopf/Fuss auf Wunsch aus.
#let stationery = brand.at("stationery", default: none)

#let stationery-path() = {
  if stationery == none { none } else if here().page() == 1 { stationery.first } else { stationery.follow }
}

#let stationery-layer() = context {
  let path = stationery-path()
  if path != none { place(top + left, image("/" + path, width: 100%, height: 100%, fit: "cover")) }
}

#let master-of(id) = {
  let key = if id == none { doc.settings.default_master } else { id }
  doc.masters.at(key, default: doc.masters.at(doc.settings.default_master, default: (header: none, footer: none, background: ())))
}

// Kopf/Fuss einer Seitenvorlage; die erste Inhaltsseite kann eine eigene Vorlage haben.
#let slot-content(master, first, slot) = context {
  let use-first = first != none and here().page() == locate(<hocx-content-start>).page()
  let source = if use-first { first } else { master }
  let node = source.at(slot, default: none)
  let hidden = stationery != none and stationery-path() != none and stationery.at(if slot == "header" { "hide_header" } else { "hide_footer" }, default: false)
  // Vorlage blendet Kopf- bzw. Fusszeile ganz aus (Studio «Kopf- und Fusszeile» → «Ausgeblendet»)
  let off = brand.at(if slot == "header" { "header_visible" } else { "footer_visible" }, default: true) == false
  // «Logo mittig» (Studio, 1.15): Logo zentriert über der Zeile der Seitenvorlage
  let center-logo = if slot == "header" { brand.at("header_logo_center", default: none) } else { none }
  if not hidden and not off and (node != none or center-logo != none) {
    // Positionsmarken der Kopf-/Fusszeile und ihres Logos (Designer D2, nur Vorschau)
    node-mark(ctx, "master:" + slot, "start")
    if center-logo != none {
      let scale = brand.at("header_logo_scale", default: 1)
      align(center, box-mark(ctx, "master:logo", image("/" + center-logo, height: 9mm * scale, fit: "contain")))
      if node != none { v(1mm, weak: true) }
    }
    if node != none { render-node(ctx, node) }
    node-mark(ctx, "master:" + slot, "end")
  }
}

// Klassifizierung (K3): Vermerk «Vertraulich» auf jeder Seite oben rechts, unabhängig von der
// Vorlage (service.prepare setzt flags.classification ab «vertraulich» und - K9-Zusatz - «Öffentlich»
// für veröffentlichte Protokolle auf Stufe 0). Im Vordergrund der
// Seite und mit festen Farben (schwarz auf weiss): weder Kopfzeile, Farbbänder, Hintergrund noch
// Farben aus Vorlage oder Erscheinungsbild («Design ändern», D4) können ihn verdecken.
#let classification-mark = doc.flags.at("classification", default: none)
#let classification-layer() = {
  if classification-mark != none and classification-mark != "" {
    place(top + right, dx: -6mm, dy: 4mm, box(
      fill: white, stroke: 0.6pt + black, inset: (x: 2mm, y: 1mm),
      text(size: 7.5pt, weight: "bold", fill: black, upper(classification-mark)),
    ))
  }
}

#let background-content(master, first, draft-watermark) = {
  stationery-layer()
  context {
    let use-first = first != none and here().page() == locate(<hocx-content-start>).page()
    let source = if use-first { first } else { master }
    for node in source.at("background", default: ()) { render-node(ctx, node) }
  }
}

#let page-args(master-id, first-id: none) = {
  let master = master-of(master-id)
  let first = if first-id != none and first-id != master-id { master-of(first-id) } else { none }
  let width = doc.page.width * 1mm
  let height = doc.page.height * 1mm
  let orientation = master.at("orientation", default: none)
  if orientation == "landscape" and width < height { (width, height) = (height, width) }
  if orientation == "portrait" and width > height { (width, height) = (height, width) }
  let margins = if stationery != none and stationery.margins != none { stationery.margins } else { master.at("margins", default: doc.page.margins) }
  (
    width: width,
    height: height,
    margin: mm-list(margins),
    columns: doc.page.columns,
    header: slot-content(master, first, "header"),
    footer: slot-content(master, first, "footer"),
    background: background-content(master, first, none),
    foreground: classification-layer(),
  )
}

#set document(title: doc.meta.title, author: if doc.meta.tenant_name == "" { "hocX" } else { doc.meta.tenant_name })
#set text(
  font: brand.fonts.body,
  size: t.base_size * 1pt,
  weight: t.weight_body,
  lang: doc.meta.language,
  hyphenate: doc.settings.hyphenate,
  fill: ctx.c.text,
)
#set par(justify: doc.settings.justify, leading: calc.max(t.line_height - 0.7, 0.1) * 1em, spacing: brand.layout.paragraph_gap * 1mm + 0.4em)
#set columns(gutter: doc.page.column_gap * 1mm)
#set heading(numbering: if doc.settings.numbering { "1.1" } else { none })
#show heading: ctx.theme.heading
#show link: it => it

// Ausschnitte für die Arbeitsfläche des Designers (service.canvas): je Knoten eine Seite in der
// Breite seines Bereichs, Höhe nach Inhalt (gekappt), ohne Kopf, Fuss und Hintergrund.
#let snippets = doc.at("snippets", default: none)
#if snippets != none {
  for snippet in snippets {
    // Oben/unten etwas Rand, damit Ober- und Unterlängen nicht abgeschnitten werden (die
    // Arbeitsfläche gleicht ihn mit einem negativen Abstand aus).
    page(width: snippet.width * 1mm, height: auto, margin: (x: 0pt, y: snippet.pad * 1mm), fill: none, header: none, footer: none, background: none, {
      // Überschriften zählen wie im Dokument weiter (Stand vor diesem Knoten)
      counter(heading).update(if snippet.headings.len() > 0 { snippet.headings } else { (0,) })
      let body = block(width: 100%, above: 0pt, below: 0pt, render-node(ctx, snippet.node))
      context {
        let size = measure(body, width: snippet.width * 1mm)
        if size.height > snippet.max_height * 1mm { block(width: 100%, height: snippet.max_height * 1mm, clip: true, body) } else { body }
      }
    })
  }
}

// Titelseite (eigene Seite, zählt nicht zur Seitennummerierung des Inhalts)
#if snippets == none and doc.title_page != none {
  let tp = doc.title_page
  let args = if tp.master != none { page-args(tp.master) } else { page-args(none) + (header: none, footer: none, background: stationery-layer()) }
  if tp.background != none { args.insert("fill", rgb(tp.background)) }
  page(..args, render-marked(ctx, tp.children))
  counter(page).update(1)
}

#if snippets == none {
  for (index, segment) in doc.segments.enumerate() {
    let first-id = if index == 0 { doc.settings.first_page_master } else { none }
    let last = index == doc.segments.len() - 1
    page(..page-args(segment.master, first-id: first-id), {
      if index == 0 { [#metadata("start") <hocx-content-start>] }
      // Briefpapier: zusätzlicher Abstand oben auf Seite 1 (Briefkopf, Adressfeld)
      if index == 0 and doc.title_page == none and stationery != none and stationery.first_page_offset > 0 { v(stationery.first_page_offset * 1mm) }
      // Eingeschränkte Fassung: vor allem Inhalt sagen, dass Teile wegen fehlender Rechte fehlen
      if index == 0 and doc.flags.at("restricted", default: none) != none { restriction-note(ctx, doc.flags.restricted) }
      render-marked(ctx, segment.nodes)
      // Prüfvermerk am Ende, falls die Vorlage keinen eigenen enthält (unten auf der letzten Seite)
      if last and doc.verify.auto {
        v(1fr, weak: true)
        block(breakable: false, above: 1.2em, width: 100%, verify-block(ctx, doc.verify.show_url, doc.verify.show_id, doc.verify.show_qr))
      }
    })
  }
}
