// Beilage «Stundennachweis» zur Rechnung (1.19 P8, Entscheid 3). Eigenständige A4-Vorlage; Daten als JSON über
// sys.inputs.data (reine Zeichenketten, kein eval). Zwischensumme je Rechnungszeile = Menge und Betrag der Zeile.

#let data = json(bytes(sys.inputs.data))
#let T = data.texts

#set text(font: ("Liberation Sans", "Arial", "DejaVu Sans"), size: 9pt)
#set page(paper: "a4", margin: (x: 20mm, top: 18mm, bottom: 18mm),
  footer: context [#set text(size: 7pt, fill: gray); #data.footer #h(1fr) #counter(page).display("1 / 1", both: true)])

#text(size: 14pt, weight: "bold")[#data.title]
#v(1mm)
#text(size: 9pt)[#data.subtitle]
#v(4mm)
#grid(columns: (auto, 1fr), column-gutter: 4mm, row-gutter: 1.5mm,
  ..data.meta.map(m => (text(weight: "bold")[#m.label], [#m.value])).flatten())
#v(5mm)

#for group in data.groups [
  #block(breakable: true, width: 100%)[
    #text(size: 10pt, weight: "bold")[#group.title]
    #v(1mm)
    #let cols = if data.persons { (22mm, 35mm, 1fr, 18mm) } else { (22mm, 1fr, 18mm) }
    #let head = if data.persons { (T.date, T.person, T.text, T.hours) } else { (T.date, T.text, T.hours) }
    #table(
      columns: cols, stroke: none, inset: (x: 1.5mm, y: 1.2mm),
      align: (x, y) => if x == cols.len() - 1 { right } else { left },
      table.hline(stroke: 0.5pt),
      ..head.map(h => text(weight: "bold")[#h]),
      table.hline(stroke: 0.5pt),
      ..group.rows.map(r => if data.persons { ([#r.date], [#r.person], [#r.text], [#r.hours]) } else { ([#r.date], [#r.text], [#r.hours]) }).flatten(),
      table.hline(stroke: 0.5pt),
      ..if data.persons { ([], [], text(weight: "bold")[#group.total_label], text(weight: "bold")[#group.hours]) }
        else { ([], text(weight: "bold")[#group.total_label], text(weight: "bold")[#group.hours]) },
    )
    #v(4mm)
  ]
]

#line(length: 100%, stroke: 0.5pt)
#grid(columns: (1fr, auto), [#text(weight: "bold")[#T.total]], [#text(weight: "bold")[#data.total_hours]])
#v(3mm)
#text(size: 8pt)[#data.rounding_note]

// Unterschriftszeilen (nur Stundennachweis aus der Zeiterfassung, wenn gewählt)
#if "signatures" in data [
  #v(14mm)
  #grid(columns: (1fr, 1fr), column-gutter: 12mm,
    [#line(length: 100%, stroke: 0.5pt) #v(1mm) #text(size: 8pt)[#data.signatures.left · #data.signatures.place]],
    [#line(length: 100%, stroke: 0.5pt) #v(1mm) #text(size: 8pt)[#data.signatures.right · #data.signatures.place]])
]

