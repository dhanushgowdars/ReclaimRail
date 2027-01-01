"""A small Excel file in and out, with nothing but the standard library.

One sheet with instructions, one to fill in with lists to choose from, and a hidden one that holds
the lists. Every cell is text, so that no program turns an amount or a time into something else.
"""

import re
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final
from xml.etree import ElementTree
from xml.sax.saxutils import escape, quoteattr

READ_ME: Final = "Read this first"
FILL_IN: Final = "Fill in"
LISTS: Final = "Lists"
MOST_BYTES: Final = 10_000_000
_MAIN: Final = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_RELS: Final = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE: Final = "http://schemas.openxmlformats.org/package/2006"
_HEAD: Final = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
# Styles by place in ``_STYLES``: given text, header, header to fill in, to fill in, title, words.
GIVEN, HEADER, ASKED, OPEN, TITLE, WORDS = range(1, 7)


class SheetError(ValueError):
    """The message never repeats what stands in a cell."""


@dataclass(frozen=True, slots=True)
class Column:
    label: str
    width: int
    fill_in: bool = False
    # What a person sees and chooses. Other words stay possible and are checked later.
    choices: tuple[str, ...] = field(default=())


def _letter(place: int) -> str:
    return chr(ord("A") + place)


def _cell(place: int, row: int, text: str, style: int) -> str:
    # Control characters are not allowed in XML. Nobody types them on purpose.
    clean = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", text)
    return (
        f'<c r="{_letter(place)}{row}" s="{style}" t="inlineStr">'
        f'<is><t xml:space="preserve">{escape(clean)}</t></is></c>'
    )


def _height(texts: Sequence[tuple[str, int]]) -> int:
    lines = max(
        sum(len(line) // max(1, width - 2) + 1 for line in text.split("\n"))
        for text, width in texts
    )
    return min(400, max(20, 16 * lines + 6))


def _sheet(columns: Sequence[int], rows: Sequence[str], after: str = "", view: str = "") -> str:
    widths = "".join(
        f'<col min="{n}" max="{n}" width="{width}" customWidth="1"/>'
        for n, width in enumerate(columns, start=1)
    )
    return (
        f'{_HEAD}<worksheet xmlns="{_MAIN}"><sheetPr><pageSetUpPr fitToPage="1"/></sheetPr>'
        f"{view}<cols>{widths}</cols><sheetData>{''.join(rows)}</sheetData>{after}"
        '<pageSetup paperSize="9" orientation="landscape" fitToHeight="0"/></worksheet>'
    )


def _row(number: int, height: int, cells: Sequence[str]) -> str:
    return f'<row r="{number}" ht="{height}" customHeight="1">{"".join(cells)}</row>'


_STYLES: Final = (
    f'{_HEAD}<styleSheet xmlns="{_MAIN}"><fonts count="3">'
    '<font><sz val="12"/><name val="Calibri"/></font>'
    '<font><b/><sz val="12"/><name val="Calibri"/></font>'
    '<font><b/><sz val="16"/><name val="Calibri"/></font></fonts>'
    '<fills count="5"><fill><patternFill patternType="none"/></fill>'
    '<fill><patternFill patternType="gray125"/></fill>'
    + "".join(
        f'<fill><patternFill patternType="solid"><fgColor rgb="{colour}"/></patternFill></fill>'
        for colour in ("FFE3E8EF", "FFFFD966", "FFFFF8E1")
    )
    + '</fills><borders count="2"><border/><border>'
    + "".join(
        f'<{side} style="thin"><color rgb="FFBFBFBF"/></{side}>'
        for side in ("left", "right", "top", "bottom")
    )
    + '</border></borders><cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="7"><xf/>'
    + "".join(
        f'<xf numFmtId="49" fontId="{font}" fillId="{fill}" borderId="{border}" '
        'applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1" '
        f'applyProtection="1"><alignment vertical="top" wrapText="1"/>'
        f'<protection locked="{locked}"/></xf>'
        for font, fill, border, locked in (
            (0, 0, 1, 1),
            (1, 2, 1, 1),
            (1, 3, 1, 1),
            (0, 4, 1, 0),
            (2, 0, 0, 1),
            (0, 0, 0, 1),
        )
    )
    + '</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/>'
    "</cellStyles></styleSheet>"
)


def write(
    path: Path,
    columns: Sequence[Column],
    rows: Sequence[Sequence[str]],
    *,
    title: str,
    instructions: Sequence[str],
) -> None:
    if path.exists():
        raise SheetError(f"{path.name} exists already. Nothing is written over")
    told = [_row(1, 30, [_cell(0, 1, title, TITLE)])]
    told += [
        _row(number, _height([(line, 95)]), [_cell(0, number, line, WORDS)])
        for number, line in enumerate(instructions, start=2)
    ]
    head = [
        _cell(place, 1, column.label, ASKED if column.fill_in else HEADER)
        for place, column in enumerate(columns)
    ]
    body = [_row(1, _height([(one.label, one.width) for one in columns]), head)]
    for number, row in enumerate(rows, start=2):
        cells = [
            _cell(place, number, text, OPEN if column.fill_in else GIVEN)
            for place, (column, text) in enumerate(zip(columns, row, strict=True))
        ]
        sizes = [(text, column.width) for column, text in zip(columns, row, strict=True)]
        body.append(_row(number, max(40, _height(sizes)), cells))
    lists = [column.choices for column in columns]
    longest = max((len(choices) for choices in lists), default=0)
    hidden = [
        _row(
            number + 1,
            20,
            [
                _cell(place, number + 1, choices[number], WORDS)
                for place, choices in enumerate(lists)
                if number < len(choices)
            ],
        )
        for number in range(longest)
    ]
    checks = [
        f'<dataValidation type="list" allowBlank="1" showErrorMessage="1" errorStyle="warning" '
        f'error="Please choose from the list." sqref="{_letter(place)}2:{_letter(place)}'
        f'{len(rows) + 1}"><formula1>{LISTS}!${_letter(place)}$1:${_letter(place)}${len(choices)}'
        "</formula1></dataValidation>"
        for place, choices in enumerate(lists)
        if choices
    ]
    lock = '<sheetProtection sheet="1" formatColumns="0" formatRows="0" formatCells="0"/>'
    after = lock + (
        f'<dataValidations count="{len(checks)}">{"".join(checks)}</dataValidations>'
        if checks
        else ""
    )
    frozen = (
        '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" '
        'activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
    )
    names = (READ_ME, FILL_IN, LISTS)
    parts = {
        "[Content_Types].xml": (
            f'{_HEAD}<Types xmlns="{_PACKAGE}/content-types">'
            '<Default Extension="rels" '
            'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            + "".join(
                f'<Override PartName="/xl/{name}.xml" ContentType="application/vnd.openxmlformats-'
                f'officedocument.spreadsheetml.{kind}+xml"/>'
                for name, kind in (
                    ("workbook", "sheet.main"),
                    ("styles", "styles"),
                    *((f"worksheets/sheet{n}", "worksheet") for n in (1, 2, 3)),
                )
            )
            + "</Types>"
        ),
        "_rels/.rels": (
            f'{_HEAD}<Relationships xmlns="{_PACKAGE}/relationships"><Relationship Id="rId1" '
            f'Type="{_RELS}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
        ),
        "xl/workbook.xml": (
            f'{_HEAD}<workbook xmlns="{_MAIN}" xmlns:r="{_RELS}"><sheets>'
            + "".join(
                f'<sheet name={quoteattr(name)} sheetId="{n}" '
                f'{"state=" + quoteattr("hidden") + " " if name == LISTS else ""}r:id="rId{n}"/>'
                for n, name in enumerate(names, start=1)
            )
            + "</sheets></workbook>"
        ),
        "xl/_rels/workbook.xml.rels": (
            f'{_HEAD}<Relationships xmlns="{_PACKAGE}/relationships">'
            + "".join(
                f'<Relationship Id="rId{n}" Type="{_RELS}/worksheet" '
                f'Target="worksheets/sheet{n}.xml"/>'
                for n in (1, 2, 3)
            )
            + f'<Relationship Id="rId4" Type="{_RELS}/styles" Target="styles.xml"/></Relationships>'
        ),
        "xl/styles.xml": _STYLES,
        "xl/worksheets/sheet1.xml": _sheet([95], told),
        "xl/worksheets/sheet2.xml": _sheet([one.width for one in columns], body, after, frozen),
        "xl/worksheets/sheet3.xml": _sheet([30] * len(columns), hidden),
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as book:
        for name, content in parts.items():
            # A fixed date: the same table gives the same file.
            book.writestr(zipfile.ZipInfo(name, (2027, 1, 1, 0, 0, 0)), content)


def _part(book: zipfile.ZipFile, name: str) -> ElementTree.Element:
    if book.getinfo(name).file_size > MOST_BYTES:
        raise ValueError
    content = book.read(name)
    if b"<!DOCTYPE" in content or b"<!ENTITY" in content:
        raise ValueError
    return ElementTree.fromstring(content)


def _text(node: ElementTree.Element | None) -> str:
    """All runs of one text. Hints for pronunciation (``rPh``) are left out."""
    if node is None:
        return ""
    runs = [node.find(f"{{{_MAIN}}}t"), *node.findall(f"{{{_MAIN}}}r/{{{_MAIN}}}t")]
    text = "".join(run.text or "" for run in runs if run is not None)
    return re.sub(r"_x([0-9A-Fa-f]{4})_", lambda found: chr(int(found[1], 16)), text)


def read(path: Path, columns: Sequence[Column]) -> list[tuple[int, list[str]]]:
    """Each row that is not empty, with its number in Excel."""
    try:
        with zipfile.ZipFile(path) as book:
            targets = {
                item.get("Id"): item.get("Target", "")
                for item in _part(book, "xl/_rels/workbook.xml.rels")
            }
            sheet = next(
                targets[item.get(f"{{{_RELS}}}id")]
                for item in _part(book, "xl/workbook.xml").iter(f"{{{_MAIN}}}sheet")
                if item.get("name") == FILL_IN
            )
            shared = (
                [_text(item) for item in _part(book, "xl/sharedStrings.xml")]
                if "xl/sharedStrings.xml" in book.namelist()
                else []
            )
            name = sheet.lstrip("/") if sheet.startswith("/") else f"xl/{sheet}"
            found: list[tuple[int, list[str]]] = []
            for row in _part(book, name).iter(f"{{{_MAIN}}}row"):
                cells = [""] * len(columns)
                number = int(row.get("r") or len(found) + 1)
                for cell in row.findall(f"{{{_MAIN}}}c"):
                    letters = re.match(r"[A-Z]+", cell.get("r") or "")
                    place = ord(letters[0]) - ord("A") if letters and len(letters[0]) == 1 else -1
                    if not 0 <= place < len(columns):
                        continue
                    value = cell.find(f"{{{_MAIN}}}v")
                    kind, written = cell.get("t"), (value.text or "") if value is not None else ""
                    if kind == "s":
                        written = shared[int(written)]
                    elif kind == "inlineStr":
                        written = _text(cell.find(f"{{{_MAIN}}}is"))
                    cells[place] = written.replace("\r\n", "\n").replace("\r", "\n").strip()
                if any(cells):
                    found.append((number, cells))
    except (
        OSError,
        zipfile.BadZipFile,
        ElementTree.ParseError,
        KeyError,
        IndexError,
        StopIteration,
        ValueError,
    ):
        raise SheetError(f"{path.name} is not the Excel file that was sent out") from None
    if not found or found[0][1] != [column.label for column in columns]:
        raise SheetError(f"{path.name}: the first row of '{FILL_IN}' was changed")
    return found[1:]


def rows_of(rows: Sequence[Mapping[str, str]], fields: Sequence[str]) -> list[list[str]]:
    return [[row.get(name, "") for name in fields] for row in rows]
