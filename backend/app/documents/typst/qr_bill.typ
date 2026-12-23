// Rechnung mit Schweizer QR-Zahlteil (F4, 1.18). Eigenständige A4-Vorlage: Briefteil oben,
// QR-Zahlteil (Empfangsschein 62×105 mm + Zahlteil 148×105 mm) unten. QR 46×46 mm, Schweizerkreuz
// 7×7 mm, Fehlerkorrektur M (option_1 = 2). Daten kommen als JSON über sys.inputs.data (reine
// Zeichenketten, kein eval - keine Markup-Interpretation von Fremdtext). Masse nach SIX Style Guide
// 1.1 (der Designer-Durchgang nach dem Mockup justiert Feinheiten, Masse bleiben fix).

#import "@preview/tiaoma:0.3.0": qrcode

#let data = json(bytes(sys.inputs.data))
#let L = data.labels

#set text(font: ("Liberation Sans", "Arial", "DejaVu Sans"), size: 10pt)
#set page(paper: "a4", margin: 0mm)

// --- Schweizerkreuz 7×7 mm (weisses Kreuz auf schwarzem Quadrat mit weissem Rand) ---------------
#let swiss-cross = box(width: 7mm, height: 7mm, fill: white, stroke: none)[
  #place(center + horizon, rect(width: 6.5mm, height: 6.5mm, fill: black))
  #place(center + horizon, rect(width: 1.3mm, height: 4.1mm, fill: white))
  #place(center + horizon, rect(width: 4.1mm, height: 1.3mm, fill: white))
]

#let qr-with-cross(payload) = box(width: 46mm, height: 46mm)[
  #place(center + horizon, qrcode(payload, options: (option_1: 2), width: 46mm, height: 46mm))
  #place(center + horizon, swiss-cross)
]

// --- Adressblock -------------------------------------------------------------------------------
#let address-block(a) = {
  if a == none {
    // Feld «Zahlbar durch (Name/Adresse)» leer lassen (Rahmen zum Ausfüllen)
    box(width: 100%, height: 18mm, stroke: 0.5pt + black)
  } else {
    [
      #text(weight: "regular")[#a.name] \
      #a.line1 \
      #a.line2
    ]
  }
}

// --- Titelzeilen -------------------------------------------------------------------------------
#let title(t, size) = text(size: size, weight: "bold")[#t]
#let heading6(t) = text(size: 6pt, weight: "bold")[#t]
#let value8 = 8pt
#let value10 = 10pt

// --- Empfangsschein (62 mm) --------------------------------------------------------------------
#let receipt = box(width: 62mm, height: 105mm, inset: 5mm)[
  #title(L.receipt, 11pt)
  #v(2mm)
  #heading6(L.account_payable_to)
  #linebreak()
  #text(size: value8)[
    #data.account \
    #data.creditor.name \
    #data.creditor.line1 \
    #data.creditor.line2
  ]
  #v(1.5mm)
  #if data.reference != "" [
    #heading6(L.reference)
    #linebreak()
    #text(size: value8)[#data.reference]
    #v(1.5mm)
  ]
  #heading6(L.payable_by)
  #linebreak()
  #if data.debtor == none [
    #box(width: 52mm, height: 14mm, stroke: 0.5pt + black)
  ] else [
    #text(size: value8)[
      #data.debtor.name \
      #data.debtor.line1 \
      #data.debtor.line2
    ]
  ]
  #v(1fr)
  #grid(columns: (auto, 1fr), gutter: 4mm,
    [#heading6(L.currency) \ #text(size: value8)[#data.currency]],
    [#heading6(L.amount) \ #text(size: value8)[#data.amount]],
  )
  #v(2mm)
  #align(right)[#heading6(L.acceptance_point)]
]

// --- Zahlteil (148 mm) -------------------------------------------------------------------------
#let payment-part = box(width: 148mm, height: 105mm, inset: 5mm)[
  #grid(columns: (51mm, 1fr), gutter: 5mm,
    // linke Spalte: Titel + QR + Betrag
    [
      #title(L.payment_part, 11pt)
      #v(3mm)
      #qr-with-cross(data.qr_payload)
      #v(3mm)
      #grid(columns: (auto, 1fr), gutter: 4mm,
        [#heading6(L.currency) \ #text(size: value10)[#data.currency]],
        [#heading6(L.amount) \ #text(size: value10)[#data.amount]],
      )
    ],
    // rechte Spalte: Konto / Referenz / Zusatzinfo / Zahlbar durch
    [
      #heading6(L.account_payable_to)
      #linebreak()
      #text(size: value10)[
        #data.account \
        #data.creditor.name \
        #data.creditor.line1 \
        #data.creditor.line2
      ]
      #v(1.5mm)
      #if data.reference != "" [
        #heading6(L.reference)
        #linebreak()
        #text(size: value10)[#data.reference]
        #v(1.5mm)
      ]
      #if data.additional_info != "" [
        #heading6(L.additional_info)
        #linebreak()
        #text(size: value10)[#data.additional_info]
        #v(1.5mm)
      ]
      #heading6(L.payable_by)
      #linebreak()
      #if data.debtor == none [
        #box(width: 65mm, height: 18mm, stroke: 0.5pt + black)
      ] else [
        #text(size: value10)[
          #data.debtor.name \
          #data.debtor.line1 \
          #data.debtor.line2
        ]
      ]
    ],
  )
]

// --- QR-Zahlteil (Trennlinien mit Schere) ------------------------------------------------------
#let qr-slip = block(width: 210mm, height: 105mm, above: 0pt, below: 0pt)[
  #place(top + left, line(length: 210mm, stroke: 0.5pt + black))
  #place(top + left, dx: 62mm, line(angle: 90deg, length: 105mm, stroke: 0.5pt + black))
  #place(top + left, dy: -1.8mm, dx: 3mm, text(size: 7pt)[\u{2702}])
  #grid(columns: (62mm, 148mm), receipt, payment-part)
]

// --- Briefteil ---------------------------------------------------------------------------------
#let letter = block(width: 170mm, inset: 0pt)[
  // Absenderzeile (Gläubiger) klein oben
  #text(size: 8pt)[#data.creditor.name · #data.creditor.line1 · #data.creditor.line2]
  #v(6mm)
  // Empfängeradresse
  #block[
    #if data.debtor == none [ #data.letter.recipient_name ] else [ #data.debtor.name ] \
    #for ln in data.letter.recipient_lines [ #ln \ ]
  ]
  #v(10mm)
  #align(right)[#text(size: 9pt)[#data.letter.place_date]]
  #v(4mm)
  #title([#data.letter.title #data.letter.number], 14pt)
  #v(2mm)
  #text(size: 9pt)[#data.letter.dates_line]
  #v(4mm)
  // MWST-Ausweis (1.19 MW): nur bei MWST-Rechnungen (sonst exakt die bisherige Darstellung)
  #let vat = data.letter.at("vat", default: none)
  #if vat == none [
    #table(
      columns: (1fr, auto, auto, auto),
      align: (left, right, right, right),
      stroke: (x, y) => if y == 0 { (bottom: 0.6pt + black) } else { (bottom: 0.2pt + luma(200)) },
      inset: (x: 3pt, y: 5pt),
      table.header(
        text(weight: "bold")[#data.letter.headings.description],
        text(weight: "bold")[#data.letter.headings.quantity],
        text(weight: "bold")[#data.letter.headings.unit],
        text(weight: "bold")[#data.letter.headings.amount],
      ),
      ..data.letter.lines.map(r => (r.description, r.quantity, r.unit, r.amount)).flatten(),
    )
    #v(2mm)
    // Rundung auf 5 Rappen (1.19 MW3): Zwischentotal und Rundungszeile, nur wenn gerundet wurde
    #let rounding = data.letter.at("rounding", default: none)
    #if rounding != none [
      #align(right)[
        #table(
          columns: (auto, auto),
          align: (right, right),
          stroke: none,
          inset: (x: 3pt, y: 2pt),
          rounding.lines_label, [#data.currency #rounding.lines_total],
          rounding.label, [#data.currency #rounding.amount],
        )
      ]
    ]
    #align(right)[
      #text(weight: "bold")[#data.letter.headings.total: #data.currency #data.letter.total]
    ]
  ] else [
    #table(
      columns: (1fr, auto, auto, auto, auto),
      align: (left, right, right, right, right),
      stroke: (x, y) => if y == 0 { (bottom: 0.6pt + black) } else { (bottom: 0.2pt + luma(200)) },
      inset: (x: 3pt, y: 5pt),
      table.header(
        text(weight: "bold")[#data.letter.headings.description],
        text(weight: "bold")[#data.letter.headings.quantity],
        text(weight: "bold")[#data.letter.headings.unit],
        text(weight: "bold")[#vat.rate_heading],
        text(weight: "bold")[#vat.amount_heading],
      ),
      ..data.letter.lines.map(r => (r.description, r.quantity, r.unit, r.rate, r.amount)).flatten(),
    )
    #v(2mm)
    #align(right)[
      #table(
        columns: (auto, auto),
        align: (right, right),
        stroke: none,
        inset: (x: 3pt, y: 2pt),
        ..vat.rows.map(r => (r.label, [#data.currency #r.amount])).flatten(),
        text(weight: "bold")[#vat.total_label],
        text(weight: "bold")[#data.currency #data.letter.total],
      )
    ]
    #v(1mm)
    #text(size: 8pt)[#vat.number_line]
  ]
  #if data.letter.message != "" [
    #v(4mm)
    #text(size: 9pt)[#data.letter.message]
  ]
]

// --- Seite -------------------------------------------------------------------------------------
#place(top + left, dx: 20mm, dy: 20mm, letter)
#place(bottom + left, qr-slip)
