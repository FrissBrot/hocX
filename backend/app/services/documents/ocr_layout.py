"""Zeilen und Spalten aus der Tesseract-Ausgabe mit Wortpositionen (1.19 I3, «Bild/PDF → Tabelle»).

Tesseract liefert mit ``tsv`` je Wort Seite, Block, Absatz, Zeile, Rechteck und Sicherheit (0-100).
Hier wird daraus rein rechnerisch ein Raster wie aus einer Tabelle:

1. **Zeilen:** Wörter nach der Zeile von Tesseract; Zeilen, die auf gleicher Höhe liegen (Tabellen-
   spalten werden manchmal als eigene Blöcke erkannt), werden zusammengeführt.
2. **Zellen:** innerhalb einer Zeile trennt eine grosse Lücke (deutlich grösser als ein Wortabstand)
   zwei Zellen.
3. **Spalten:** die linken Kanten der Zellen aller Zeilen werden zu Spalten gruppiert; jede Zelle kommt
   in die nächste Spalte. Hat nur ein kleiner Teil der Zeilen mehrere Zellen, ist es keine Tabelle:
   dann wird jede Zeile ein Text mit « | » zwischen den Teilen (``event_free_parse.split_line`` trennt
   dort).
4. **Sicherheit je Zeile:** Mittel und Minimum der Wörter; tief = Zeile «unsicher».

Reine Rechnung auf Text und Zahlen, kein Bild wird hier dekodiert (Parser-Grenze C-06).
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field

# Sicherheit (Tesseract 0-100): darunter gilt eine Zeile als unsicher gelesen
LOW_ROW_CONFIDENCE = 70
LOW_WORD_CONFIDENCE = 45
# Ab diesem Anteil Zeilen mit mehreren Zellen gilt das Bild als Tabelle
TABLE_ROW_SHARE = 0.4
# Genug für 150 Zeilen einer Liste; begrenzt die Rechnung im Webprozess (Security-Review I3)
MAX_WORDS = 5000
MAX_COLUMNS = 12


@dataclass(frozen=True)
class Word:
    page: int
    block: int
    paragraph: int
    line: int
    left: int
    top: int
    width: int
    height: int
    confidence: float
    text: str

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def center_y(self) -> float:
        return self.top + self.height / 2


@dataclass
class Row:
    page: int
    words: list[Word] = field(default_factory=list)

    @property
    def top(self) -> float:
        return min(word.top for word in self.words)

    @property
    def center_y(self) -> float:
        return statistics.fmean(word.center_y for word in self.words)

    @property
    def height(self) -> float:
        return statistics.median(word.height for word in self.words)


@dataclass
class Layout:
    grid: list[list[str]]
    # je Rasterzeile: (mittlere Sicherheit, kleinste Sicherheit)
    confidence: list[tuple[int, int]]
    words: int
    mean_confidence: int
    is_table: bool

    def low_confidence_rows(self) -> set[int]:
        """Rasterzeilen (0-basiert), die unsicher gelesen sind."""
        return {
            index for index, (mean, minimum) in enumerate(self.confidence)
            if mean < LOW_ROW_CONFIDENCE or minimum < LOW_WORD_CONFIDENCE
        }


def parse_tsv(text: str, *, page_offset: int = 0) -> list[Word]:
    """Wörter (Ebene 5) aus der TSV-Ausgabe von Tesseract; Kopfzeile und Leerwörter fallen weg."""
    words: list[Word] = []
    for line in text.splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) < 12 or parts[0] != "5":
            continue
        content = parts[11].strip()
        if not content:
            continue
        try:
            numbers = [int(value) for value in parts[1:10]]
            confidence = float(parts[10])
        except ValueError:
            continue
        if not 0 <= confidence <= 100:  # auch nan
            continue
        page, block, paragraph, line_number, _word, left, top, width, height = numbers
        words.append(Word(page + page_offset, block, paragraph, line_number, left, top, width, height, confidence, content[:200]))
        if len(words) >= MAX_WORDS:
            break
    return words


def _rows(words: list[Word]) -> list[Row]:
    by_line: dict[tuple[int, int, int, int], Row] = {}
    for word in words:
        by_line.setdefault((word.page, word.block, word.paragraph, word.line), Row(page=word.page)).words.append(word)
    rows = sorted(by_line.values(), key=lambda row: (row.page, row.center_y))
    if not rows:
        return []
    typical = statistics.median(row.height for row in rows) or 1
    merged: list[Row] = []
    # Mittelpunkt der zuletzt gebildeten Zeile laufend nachgeführt (Summe, Anzahl) statt neu berechnet
    center_sum, center_count = 0.0, 0
    for row in rows:
        target = merged[-1] if merged else None
        row_center = row.center_y
        if (
            target is not None and target.page == row.page
            and abs(center_sum / center_count - row_center) < 0.55 * typical
            and not _overlap_horizontally(target, row)
        ):
            target.words.extend(row.words)
            center_sum += sum(word.center_y for word in row.words)
            center_count += len(row.words)
        else:
            merged.append(Row(page=row.page, words=list(row.words)))
            center_sum, center_count = sum(word.center_y for word in row.words), len(row.words)
    for row in merged:
        row.words.sort(key=lambda word: word.left)
    return merged


def _overlap_horizontally(first: Row, second: Row) -> bool:
    """Überlappen sich die Wörter zweier Zeilen waagrecht? Über sortierte Intervalle (n log n)."""
    intervals = sorted([(word.left, word.right, 0) for word in first.words] + [(word.left, word.right, 1) for word in second.words])
    reach = {0: -1, 1: -1}
    for left, right, side in intervals:
        if left < reach[1 - side]:
            return True
        reach[side] = max(reach[side], right)
    return False


def _cells(row: Row, gap: float) -> list[tuple[int, list[Word]]]:
    cells: list[tuple[int, list[Word]]] = []
    for word in row.words:
        if cells and word.left - cells[-1][1][-1].right <= gap:
            cells[-1][1].append(word)
        else:
            cells.append((word.left, [word]))
    return cells


def build_layout(words: list[Word]) -> Layout:
    rows = _rows(words)
    if not rows:
        return Layout(grid=[], confidence=[], words=0, mean_confidence=0, is_table=False)
    typical = statistics.median(word.height for word in words) or 1
    # Lücke zwischen Zellen: deutlich mehr als ein Wortabstand (etwa eine halbe Zeichenhöhe)
    gap = 1.6 * typical
    row_cells = [_cells(row, gap) for row in rows]
    multi = sum(1 for cells in row_cells if len(cells) > 1)
    is_table = multi >= max(2, TABLE_ROW_SHARE * len(rows))
    confidence = [
        (round(statistics.fmean(word.confidence for word in row.words)), round(min(word.confidence for word in row.words)))
        for row in rows
    ]
    mean_confidence = round(statistics.fmean(word.confidence for word in words))
    if not is_table:
        grid = [[" | ".join(" ".join(word.text for word in cell) for _left, cell in cells)] for cells in row_cells]
        return Layout(grid=grid, confidence=confidence, words=len(words), mean_confidence=mean_confidence, is_table=False)
    columns = _columns([left for cells in row_cells for left, _cell in cells], tolerance=3 * typical)
    grid: list[list[str]] = []
    for cells in row_cells:
        values = [""] * len(columns)
        for left, cell in cells:
            index = min(range(len(columns)), key=lambda position: abs(columns[position] - left))
            text = " ".join(word.text for word in cell)
            values[index] = f"{values[index]} {text}".strip()
        grid.append(values)
    return Layout(grid=grid, confidence=confidence, words=len(words), mean_confidence=mean_confidence, is_table=True)


def _columns(lefts: list[int], *, tolerance: float) -> list[float]:
    """Linke Kanten zu Spalten gruppieren (1D, nach Abstand); höchstens ``MAX_COLUMNS``."""
    if not lefts:
        return [0.0]
    groups: list[list[int]] = []
    for left in sorted(lefts):
        if groups and left - groups[-1][-1] <= tolerance:
            groups[-1].append(left)
        else:
            groups.append([left])
    # Seltene Kanten (einzelne, eingerückte Wörter) nicht als eigene Spalte, solange es zu viele sind
    minimum = max(1, len(lefts) // 50)
    strong = [group for group in groups if len(group) >= minimum] or groups
    while len(strong) > MAX_COLUMNS:
        smallest = min(range(len(strong)), key=lambda index: len(strong[index]))
        strong.pop(smallest)
    return [statistics.fmean(group) for group in strong]
