"""Your own tracker sheet: researchers already in it (emailed, parked, planned) are not suggested again.

Point SCOUT_TRACKER (in .env) or --tracker at an .xlsx or .csv file. Every cell of every sheet is read; a
researcher counts as tracked when their first and last name both appear in the same cell (so "Prof. Meera
Iyer (emailed)" matches Meera Iyer). The file is only read, never written, and stays on your machine.
"""
import csv
import re
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
TITLES = {"prof", "professor", "dr", "mr", "ms", "mrs", "sir"}


def plain(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def _xlsx_cells(path: Path) -> list[str]:
    z = zipfile.ZipFile(path)
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS):
            shared.append("".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t")))
    cells = []
    for name in z.namelist():
        if not re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name):
            continue
        for c in ET.fromstring(z.read(name)).iter(f"{{{NS['m']}}}c"):
            v = c.find("m:v", NS)
            if c.get("t") == "s" and v is not None:
                cells.append(shared[int(v.text)])
            elif c.get("t") == "inlineStr":
                cells.append("".join(t.text or "" for t in c.iter(f"{{{NS['m']}}}t")))
            elif v is not None and v.text:
                cells.append(v.text)
    return cells


def load_cells(path: str | Path) -> list[str]:
    """Every text cell in the tracker, in plain lower case. Missing file: an empty list."""
    path = Path(path).expanduser()
    if not path.exists():
        return []
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        cells = _xlsx_cells(path)
    else:
        with open(path, newline="", encoding="utf-8", errors="replace") as f:
            cells = [c for row in csv.reader(f) for c in row]
    return [plain(c) for c in cells if c and len(c) >= 3]


def name_key(name: str) -> tuple[str, str] | None:
    """(first, last) name parts long enough to match on, ignoring titles and initials."""
    parts = [w for w in re.split(r"[\s.,]+", plain(re.sub(r"\(.*?\)", " ", name or ""))) if w and w not in TITLES]
    long = [w for w in parts if len(w) >= 3]
    if len(long) >= 2:
        return long[0], long[-1]
    if len(long) == 1 and len(parts) >= 2:          # "Kala S": the long part plus the initial
        other = next(w for w in parts if w != long[0])
        return long[0], other
    return None


def tracked(name: str, cells: list[str]) -> str:
    """The tracker cell that names this researcher, or ''."""
    key = name_key(name)
    if not key or not cells:
        return ""
    a, b = (re.compile(rf"\b{re.escape(k)}\b") for k in key)
    return next((c for c in cells if a.search(c) and b.search(c)), "")
