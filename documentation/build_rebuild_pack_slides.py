"""Build the three-page Rebuild Pack Generator introduction PDF."""

from pathlib import Path


PAGE_W, PAGE_H = 960, 540
OUT = Path(__file__).with_name("rebuild-pack-slide.pdf")

NAVY = (0.055, 0.082, 0.133)
PANEL = (0.090, 0.125, 0.188)
PANEL_LIGHT = (0.125, 0.165, 0.231)
PAPER = (0.957, 0.969, 0.980)
WHITE = (1.0, 1.0, 1.0)
INK = (0.090, 0.125, 0.188)
MUTED = (0.390, 0.445, 0.520)
MUTED_LIGHT = (0.690, 0.745, 0.820)
TEAL = (0.255, 0.835, 0.722)
BLUE = (0.365, 0.635, 0.965)
AMBER = (1.0, 0.690, 0.365)
LINE = (0.855, 0.886, 0.918)


def color(value):
    return " ".join(f"{part:.3f}" for part in value)


def esc(value):
    value = value.encode("cp1252", "replace").decode("cp1252")
    return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


class Slide:
    def __init__(self, background):
        self.commands = [f"{color(background)} rg 0 0 {PAGE_W} {PAGE_H} re f"]

    def rect(self, x, y, w, h, fill, stroke=None, width=1):
        if stroke:
            self.commands.append(f"{color(stroke)} RG {width} w")
        if fill:
            self.commands.append(f"{color(fill)} rg")
        mode = "B" if fill and stroke else "f" if fill else "S"
        self.commands.append(f"{x} {y} {w} {h} re {mode}")

    def round_rect(self, x, y, w, h, r, fill, stroke=None, width=1):
        k = 0.55228475
        if stroke:
            self.commands.append(f"{color(stroke)} RG {width} w")
        if fill:
            self.commands.append(f"{color(fill)} rg")
        p = [f"{x+r} {y} m", f"{x+w-r} {y} l"]
        p.append(f"{x+w-r+k*r} {y} {x+w} {y+r-k*r} {x+w} {y+r} c")
        p.append(f"{x+w} {y+h-r} l")
        p.append(f"{x+w} {y+h-r+k*r} {x+w-r+k*r} {y+h} {x+w-r} {y+h} c")
        p.append(f"{x+r} {y+h} l")
        p.append(f"{x+r-k*r} {y+h} {x} {y+h-r+k*r} {x} {y+h-r} c")
        p.append(f"{x} {y+r} l")
        p.append(f"{x} {y+r-k*r} {x+r-k*r} {y} {x+r} {y} c h")
        p.append("B" if fill and stroke else "f" if fill else "S")
        self.commands.append(" ".join(p))

    def line(self, x1, y1, x2, y2, stroke, width=1):
        self.commands.append(
            f"{color(stroke)} RG {width} w {x1} {y1} m {x2} {y2} l S"
        )

    def circle(self, x, y, r, fill, stroke=None, width=1):
        k = 0.55228475 * r
        if stroke:
            self.commands.append(f"{color(stroke)} RG {width} w")
        if fill:
            self.commands.append(f"{color(fill)} rg")
        path = (
            f"{x+r} {y} m {x+r} {y+k} {x+k} {y+r} {x} {y+r} c "
            f"{x-k} {y+r} {x-r} {y+k} {x-r} {y} c "
            f"{x-r} {y-k} {x-k} {y-r} {x} {y-r} c "
            f"{x+k} {y-r} {x+r} {y-k} {x+r} {y} c "
            f"{'B' if fill and stroke else 'f' if fill else 'S'}"
        )
        self.commands.append(path)

    def text(self, x, y, value, size=14, fill=INK, font="F1"):
        self.commands.append(
            f"BT /{font} {size} Tf {color(fill)} rg 1 0 0 1 {x} {y} Tm ({esc(value)}) Tj ET"
        )

    def footer(self, number, dark=False):
        shade = MUTED_LIGHT if dark else MUTED
        rule = PANEL_LIGHT if dark else LINE
        self.line(48, 42, 912, 42, rule, 0.7)
        self.text(48, 22, "REBUILD PACK GENERATOR  /  PROJECT INTRODUCTION", 8, shade, "F2")
        self.text(876, 22, f"{number:02d} / 03", 9, shade, "F2")

    def content(self):
        return "\n".join(self.commands).encode("cp1252", "replace")


def slide_one():
    s = Slide(NAVY)
    s.rect(0, 0, 12, PAGE_H, TEAL)
    s.circle(66, 478, 5, TEAL)
    s.text(82, 475, "PROJECT INTRODUCTION", 10, MUTED_LIGHT, "F2")
    s.text(60, 400, "From website to", 37, WHITE, "F2")
    s.text(60, 354, "rebuild-ready plan", 37, WHITE, "F2")
    s.text(62, 309, "Turn an authorized public website into clear,", 16, MUTED_LIGHT)
    s.text(62, 285, "evidence-grounded material for a future rebuild.", 16, MUTED_LIGHT)

    s.round_rect(60, 112, 430, 126, 14, PANEL)
    s.text(82, 207, "THE PROJECT IN ONE LINE", 9, TEAL, "F2")
    s.text(82, 176, "Observe the site. Explain what is there.", 17, WHITE, "F2")
    s.text(82, 151, "Package the findings for people and coding tools.", 13, MUTED_LIGHT)

    s.round_rect(535, 112, 360, 326, 18, PANEL)
    s.text(565, 401, "A controlled path from URL to usable outputs", 13, WHITE, "F2")
    nodes = [
        (TEAL, "01", "Observe", "Crawl pages and capture visible evidence"),
        (BLUE, "02", "Analyze", "One LLM stage interprets each page"),
        (AMBER, "03", "Deliver", "Generate a structured Rebuild Pack"),
    ]
    for index, (accent, number, title, detail) in enumerate(nodes):
        y = 337 - index * 76
        if index < 2:
            s.line(589, y - 8, 589, y - 51, PANEL_LIGHT, 2)
        s.circle(589, y, 16, accent)
        s.text(579, y - 4, number, 8, NAVY, "F2")
        s.text(620, y + 4, title, 15, WHITE, "F2")
        s.text(620, y - 16, detail, 10, MUTED_LIGHT)
    s.round_rect(565, 135, 294, 30, 8, PANEL_LIGHT)
    s.text(581, 146, "CONTENT MAP  /  PAGE DOCS  /  REBUILD BRIEF", 8, WHITE, "F2")

    s.text(60, 77, "A practical bridge from a live site to a documented rebuild", 12, TEAL, "F2")
    s.footer(1, dark=True)
    return s


def slide_two():
    s = Slide(PAPER)
    s.text(48, 477, "HOW A RUN WORKS", 9, MUTED, "F2")
    s.text(48, 443, "Five phases. One clear handoff.", 27, INK, "F2")
    s.text(48, 417, "Each phase turns observed pages into material ready for a rebuild.", 12, MUTED)

    cards = [
        ("01", "Submit &\nvalidate", ["Authorized public URL", "Safety and run limits", "No login or form actions"], BLUE, "GUARDRAILS"),
        ("02", "Crawl &\nextract", ["Respect robots.txt", "Capture visible pages", "Save page records"], TEAL, "DETERMINISTIC"),
        ("03", "Analyze each\npage", ["Classify and summarize", "Claims tied to evidence", "One LLM stage"], AMBER, "LLM: ANALYZER"),
        ("04", "Synthesize &\nvalidate", ["Group routes and types", "Check evidence and links", "Build site model"], BLUE, "DETERMINISTIC"),
        ("05", "Generate &\ndeliver", ["Brief, docs and map", "Download files or ZIP", "Google Sheets export"], TEAL, "DETERMINISTIC"),
    ]
    x_positions = [48, 225, 402, 579, 756]
    card_w = 156
    for i, (number, title, details, accent, tag) in enumerate(cards):
        x = x_positions[i]
        s.round_rect(x, 157, card_w, 230, 10, WHITE, LINE, 0.8)
        s.round_rect(x + 13, 353, 38, 22, 7, accent)
        s.text(x + 22, 360, number, 9, NAVY, "F2")
        title_lines = title.split("\n")
        for j, line in enumerate(title_lines):
            s.text(x + 13, 325 - j * 21, line, 15, INK, "F2")
        s.line(x + 13, 276, x + card_w - 13, 276, LINE, 0.8)
        for j, detail in enumerate(details):
            y = 251 - j * 27
            s.circle(x + 18, y + 4, 2.5, accent)
            s.text(x + 27, y, detail, 8.3, MUTED)
        s.round_rect(x + 13, 161, card_w - 26, 18, 6, PAPER)
        s.text(x + 20, 167, tag, 7, accent if accent != AMBER else (0.75, 0.40, 0.12), "F2")
        if i < len(cards) - 1:
            mid = x + card_w + 8
            s.line(mid, 275, mid + 12, 275, MUTED_LIGHT, 1.5)
            s.line(mid + 8, 279, mid + 12, 275, MUTED_LIGHT, 1.5)
            s.line(mid + 8, 271, mid + 12, 275, MUTED_LIGHT, 1.5)

    s.round_rect(48, 92, 864, 42, 8, NAVY)
    s.circle(69, 113, 5, AMBER)
    s.text(85, 109, "Only the page Analyzer calls the LLM. Site synthesis, validation and file generation use deterministic code.", 11, WHITE, "F2")
    s.footer(2)
    return s


def slide_three():
    s = Slide(NAVY)
    s.round_rect(48, 461, 156, 24, 7, PANEL_LIGHT)
    s.circle(63, 473, 3.5, TEAL)
    s.text(75, 469, "LIVE APP WALKTHROUGH", 8, TEAL, "F2")
    s.text(48, 422, "From a submitted URL to a usable pack", 26, WHITE, "F2")
    s.text(48, 394, "Follow one run through the app and see where each output comes from.", 12, MUTED_LIGHT)

    flow = [
        ("01", "Start a run", "Enter an authorized URL and confirm permission."),
        ("02", "Follow progress", "See the crawl move through its page limit."),
        ("03", "Inspect the findings", "Review page analysis, evidence and the content map."),
        ("04", "Take the outputs", "Download the Rebuild Pack or export to Google Sheets."),
    ]
    for i, (num, title, detail) in enumerate(flow):
        y = 333 - i * 67
        s.circle(68, y, 15, TEAL if i == 0 else PANEL_LIGHT, TEAL if i == 0 else None, 0.8)
        s.text(59, y - 4, num, 8, NAVY if i == 0 else MUTED_LIGHT, "F2")
        if i < len(flow) - 1:
            s.line(68, y - 16, 68, y - 52, PANEL_LIGHT, 2)
        s.text(98, y + 4, title, 14, WHITE, "F2")
        s.text(98, y - 16, detail, 10, MUTED_LIGHT)

    s.round_rect(570, 160, 340, 224, 14, PANEL)
    s.text(598, 350, "WHAT TO NOTICE", 9, TEAL, "F2")
    notes = [
        ("Evidence", "Claims should point back to observed page content."),
        ("Boundaries", "The analyzer is the only LLM stage."),
        ("Deliverables", "The map and files make findings easy to use."),
    ]
    for i, (title, detail) in enumerate(notes):
        y = 313 - i * 51
        s.circle(603, y + 3, 3.2, (TEAL, BLUE, AMBER)[i])
        s.text(617, y, title, 11, WHITE, "F2")
        s.text(617, y - 17, detail, 8.5, MUTED_LIGHT)
    s.round_rect(598, 177, 284, 28, 7, PANEL_LIGHT)
    s.text(616, 187, "NEXT: OPEN THE APP AND START A RUN  ->", 8, TEAL, "F2")

    s.text(48, 78, "Demo with a fixture site or a public site you own or are authorized to analyze.", 10, MUTED_LIGHT)
    s.footer(3, dark=True)
    return s


def build_pdf(slides, destination):
    objects = []

    def add(data):
        objects.append(data)
        return len(objects)

    catalog_id = add(b"")
    pages_id = add(b"")
    regular_id = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    bold_id = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    italic_id = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Oblique /Encoding /WinAnsiEncoding >>")

    page_ids = []
    for slide in slides:
        stream = slide.content()
        content_id = add(
            f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream"
        )
        page_id = add(
            f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {PAGE_W} {PAGE_H}] "
            f"/Resources << /Font << /F1 {regular_id} 0 R /F2 {bold_id} 0 R /F3 {italic_id} 0 R >> >> "
            f"/Contents {content_id} 0 R >>".encode()
        )
        page_ids.append(page_id)

    objects[catalog_id - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode()
    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
    objects[pages_id - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode()

    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for number, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode())
        output.extend(body)
        output.extend(b"\nendobj\n")
    xref = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n".encode()
    )
    destination.write_bytes(output)


if __name__ == "__main__":
    build_pdf([slide_one(), slide_two(), slide_three()], OUT)
    print(f"Wrote {OUT}")
