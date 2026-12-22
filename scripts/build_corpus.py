"""Rebuild the reviewed snapshot from the two original government publications."""
import argparse
import hashlib
import json
import re
from html.parser import HTMLParser
from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
COI = "https://www.legislative.gov.in/static/uploads/2025/07/c9fe9c9b6840524844316f74bb1c556c.pdf"
BNS = "https://www.ncrb.mha.gov.in/uploads/SankalanPortal/ChaptersBNS.html"
NOTIFICATION = "https://www.mha.gov.in/files/whats_new_documents/BhartiyaNyayaSanhita_24022024.pdf#page=2"


def clean(text):
    return " ".join(text.split())


class Sections(HTMLParser):
    """Read only the numbered section containers and keep paragraph boundaries."""

    def __init__(self):
        super().__init__()
        self.sections = {}
        self.depth = 0
        self.paragraph = None

    def handle_starttag(self, tag, attrs):
        identifier = dict(attrs).get("id", "")
        if tag == "span":
            if self.depth:
                self.depth += 1
            elif identifier.isdigit():
                self.depth = 1
                self.rows = self.sections[identifier] = []
        if self.depth and tag == "p":
            self.paragraph = []
        if tag == "br" and self.paragraph is not None:
            self.paragraph.append(" ")

    def handle_data(self, text):
        if self.paragraph is not None:
            self.paragraph.append(text)

    def handle_endtag(self, tag):
        if tag == "p" and self.paragraph is not None:
            line = clean("".join(self.paragraph))
            if line:
                self.rows.append(line)
            self.paragraph = None
        if tag == "span" and self.depth:
            self.depth -= 1


def bns_records(path):
    parser = Sections()
    parser.feed(path.read_text(encoding="utf-8-sig"))
    for i in range(1, 359):
        number = str(i)
        rows = parser.sections[number].copy()
        heading = "Short title, commencement, and application" if i == 1 else rows.pop(0)
        heading = re.sub(r"\s*\((?:Change|New Addition|New|Addition)\)\.?", "", heading, flags=re.I).strip(" .")
        if not rows or not re.match(rf"^{number}\s*[.)]", rows[0]):
            raise ValueError(f"Review the markup at BNS section {number}: {rows[:1]}")
        yield ["BNS", number, heading, BNS + "#" + number, "\n\n".join(rows)]


def constitution_records(path):
    pages = [page.extract_text() for page in PdfReader(path).pages]
    if len(pages) != 402:
        raise ValueError("Review page boundaries for this edition.")
    # The contents page prints some pairs of article numbers in one column.
    toc = dict(re.findall(r"(?m)^\s*\[?(\d{1,3}[A-Z]{0,3})\s*\.\s*([^\n]+)", "\n".join(pages[3:30])))
    toc.update({"232": "Interpretation", "239A": "Creati", "303": "Restrictions"})
    for number in ("330", "330A", "332", "332A", "334", "334A"):
        toc[number] = "Reservation"
    # Article 238 is an unnumbered omission on PDF page 142.
    toc["238"] = "Omitted"
    ordered = sorted(toc, key=lambda n: (int(re.match(r"\d+", n)[0]), n.lstrip("0123456789")))
    body = "\f".join(pages[32:283])
    anchors = []
    offset = 0
    for number in ordered:
        word = re.search(r"[A-Za-z]+", toc[number])[0]
        pattern = rf"(?m)^[^\w\n\f]*(?:\d{{1,2}}[*\s]*\[?\s*)?{number}\s*\.\s*(?:\d*\s*\[\s*)*{word}\b"
        if number == "238":
            pattern = r"(?m)^\[The States in Part B of the First Schedule\]"
        match = re.compile(pattern, re.I).search(body, offset)
        if not match:
            raise ValueError(f"Review Article {number} against the contents and body.")
        anchors.append((match.start(), number))
        offset = match.end()
    yield ["Constitution", "Preamble", "Preamble", COI + "#page=32", clean(pages[31])]
    for index, (start, number) in enumerate(anchors):
        end = anchors[index + 1][0] if index + 1 < len(anchors) else len(body)
        fragments = body[start:end].split("\f")
        page = body.count("\f", 0, start) + 33
        first = clean(fragments[0])
        heading = re.split(re.escape(number) + r"\s*\.\s*", first, maxsplit=1)[-1]
        heading = re.sub(r"^(?:\d*\[\s*)+", "", heading)
        title = re.split(r"\.\s*(?:[—⎯–-]|\[)|[—⎯]|\]\s*\.", heading, maxsplit=1)[0].strip(" .[]")
        if len(title) > 170:
            title = toc[number].strip(" [.")
        if number == "238":
            title = "Omitted"
        for n, fragment in enumerate(fragments, page):
            # The print edition groups editorial notes at the foot of each page.
            fragment = re.sub(r"(?m)^\s*(?=\d+[.]?\s+(?:Ins\.|Subs\.|Added by|Art\.|Omitted by|Rep\.))",
                              "\n[PDF page notes]\n", fragment, count=1)
            text = clean(fragment)
            # Headers and chapter labels between articles carry no operative text.
            if len(text) < 12 or (n > page and (text.isupper() or
                                  (len(text) < 90 and not re.search(r"[.;:)\]]", text)))):
                continue
            yield ["Constitution", number, title, COI + f"#page={n}", text]
    for n, page_text in enumerate(pages[283:], 284):
        if clean(page_text):
            yield ["Constitution", "", "Schedules and appendices", COI + f"#page={n}", clean(page_text)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("constitution_pdf", type=Path)
    parser.add_argument("bns_html", type=Path)
    args = parser.parse_args()
    for path, digest in (
        (args.constitution_pdf, "4c8e93689ec245e26db08e22b5ff3ad645c98736f0e5b7c8b6638acd7861f85b"),
        (args.bns_html, "7d25273c0291f8e2a5cffa7e5ce2992bfff6e8b53b85a021e850384d45a1db8d"),
    ):
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"{path.name} differs from the reviewed edition. Review its layout before rebuilding.")
    records = [*constitution_records(args.constitution_pdf), *bns_records(args.bns_html)]
    records.append(["Notification", "", "BNS commencement · S.O. 850(E), 23 February 2024", NOTIFICATION,
                    "Under this notification the BNS provisions commenced on 1 July 2024, except section 106(2). "
                    "The notification does not establish whether a later instrument commenced section 106(2)."])
    target = ROOT / "data" / "library.jsonl"
    replacement = target.with_suffix(".tmp")
    replacement.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records), encoding="utf-8")
    replacement.replace(target)
    print(f"Wrote {len(records)} source records.")


if __name__ == "__main__":
    main()
