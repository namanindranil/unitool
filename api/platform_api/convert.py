"""Convert a downloaded CR attachment into text the agent can Read: .xlsx/.xlsm -> one CSV per sheet,
.docx -> .txt, .pptx -> .txt, and for every CSV (given or produced) a .summary.txt with row count, columns
and top values per column, so large sheets can be tallied without reading every row.
Usage: python -I convert.py './input/attachments/<file>'"""
from __future__ import annotations

import csv
import html
import re
import sys
import zipfile
from pathlib import Path

MAX_ROWS = 2000
TOP = 15


def summarize_csv(path: Path) -> Path:
    from collections import Counter
    with open(path, newline="", encoding="utf-8", errors="replace") as fh:
        rows = list(csv.reader(fh))
    out = path.with_name(path.name + ".summary.txt")
    if not rows:
        out.write_text("empty file\n")
        return out
    header, body = rows[0], rows[1:]
    lines = [f"file: {path.name}", f"data rows: {len(body)}", f"columns ({len(header)}): {', '.join(header)}", ""]
    for i, col in enumerate(header):
        values = Counter(r[i].strip() if i < len(r) else "" for r in body)
        blanks = values.pop("", 0)
        top = ", ".join(f"{v!r}: {n}" for v, n in values.most_common(TOP))
        lines.append(f"[{col}] distinct {len(values)}, blank {blanks}; top: {top}")
    out.write_text("\n".join(lines) + "\n")
    return out


def xml_text(xml: str, para_tag: str) -> str:
    xml = re.sub(rf"</{para_tag}>", "\n", xml)
    return html.unescape(re.sub(r"<[^>]+>", "", xml))


def main() -> None:
    src = Path(sys.argv[1]).resolve()
    base = (Path.cwd() / "input" / "attachments").resolve()
    if src.parent != base or not src.is_file():
        sys.exit("file must be inside ./input/attachments")
    suffix = src.suffix.lower()
    made = []
    if suffix in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        wb = load_workbook(src, read_only=True, data_only=True)
        for ws in wb.worksheets:
            out = src.with_name(f"{src.stem}.{re.sub(r'[^A-Za-z0-9._-]', '_', ws.title)}.csv")
            with open(out, "w", newline="") as fh:
                w = csv.writer(fh)
                for i, row in enumerate(ws.iter_rows(values_only=True)):
                    if i >= MAX_ROWS:
                        w.writerow([f"...clipped at {MAX_ROWS} rows"])
                        break
                    w.writerow(["" if v is None else v for v in row])
            made.append(out)
        wb.close()
    elif suffix == ".docx":
        with zipfile.ZipFile(src) as z:
            text = xml_text(z.read("word/document.xml").decode("utf8", "ignore"), "w:p")
        out = src.with_suffix(".txt")
        out.write_text(text)
        made.append(out)
    elif suffix == ".pptx":
        with zipfile.ZipFile(src) as z:
            slides = sorted(n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n))
            text = "\n\n".join(f"--- {n}\n" + xml_text(z.read(n).decode("utf8", "ignore"), "a:p") for n in slides)
        out = src.with_suffix(".txt")
        out.write_text(text)
        made.append(out)
    elif suffix == ".csv":
        pass
    else:
        sys.exit(f"{suffix} not converted: Read handles pdf, images and text directly")
    for csv_path in [p for p in [src, *made] if p.suffix.lower() == ".csv"]:
        made.append(summarize_csv(csv_path))
    print("\n".join(f"./input/attachments/{p.name}" for p in made))


if __name__ == "__main__":
    main()
