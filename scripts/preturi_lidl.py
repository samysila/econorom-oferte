"""
Transformă lista zilnică „Prețurile la zi” publicată de Lidl România (PDF) într-un JSON pentru Econorom.

Rulează zilnic în depozitul GitHub cu oferte (vezi docs/PRETURI_RAFT.md), prin GitHub Actions:
    python preturi_lidl.py preturi-raft/lidl.json

Ce face:
- descarcă PDF-ul public, cu un User-Agent care spune cine suntem (fără să ne dăm drept browser);
- citește tabelul (Denumire comercială, Gramaj, Categorie, Preț vânzare) după pozițiile coloanelor;
- păstrează doar produsele alimentare (fără băuturi, cosmetice, detergenți, tutun etc.);
- scrie JSON-ul numai dacă tabelul arată ca de obicei. Altfel se oprește cu eroare și fișierul
  publicat anterior rămâne neschimbat. Aplicația ignoră singură prețurile mai vechi de câteva zile.

Nu se publică PDF-ul, ci doar prețurile (date factuale publicate de magazin, cu sursa și data).
"""

import hashlib
import io
import json
import re
import sys
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone, timedelta

from pypdf import PdfReader

SOURCE_PAGE = "https://www.lidl.ro/c/preturile-la-zi/s10019622"
PDF_URL = "https://www.lidl.ro/explore/assets/webPriceData/ro/preturiZilniceLidl.pdf"
USER_AGENT = "EconoromPreturiRaft/1.0 (aplicatie de retete din oferte; o cerere pe zi)"

# Categoriile Lidl care nu sunt mâncare de gătit. Aplicația le filtrează oricum, a doua oară.
EXCLUDED_CATEGORIES = {
    "bauturi", "cafea", "ceai", "cosmetice", "uz casnic", "detergenti", "hrana pentru animale",
    "tigari si tigarete", "otc", "suplimente alimentare", "baby", "hartie igienica si servetele",
    "produse pentru curatenie",
}

# Pozițiile coloanelor (x, în puncte PDF), măsurate pe fișierul din 16.12.2026:
# denumire ≈ 53, gramaj ≈ 264, categorie ≈ 380, preț ≈ 495–499.
COLUMN_LIMITS = (200, 340, 460)
HEADER = "denumire comerciala"
PRICE = re.compile(r"^\d{1,5},\d{2}$")
MIN_ROWS = 800          # azi sunt ~2.575 de rânduri; mult mai puține = formatul s-a schimbat
MAX_PRICE_BANI = 10_000_00
BUCHAREST = timezone(timedelta(hours=2))


def download(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read(20 * 1024 * 1024)
    if not data.startswith(b"%PDF"):
        raise SystemExit("Răspunsul nu este un PDF: nu public nimic.")
    return data


def column(x: float) -> int:
    for i, limit in enumerate(COLUMN_LIMITS):
        if x < limit:
            return i
    return len(COLUMN_LIMITS)


def read_rows(reader: PdfReader) -> list[list[str]]:
    rows = []
    for page in reader.pages:
        parts = []

        def visit(text, cm, tm, font_dict, font_size):
            if text.strip():
                parts.append((tm[4], tm[5], text))

        page.extract_text(visitor_text=visit)
        # Rândurile se grupează după y, cu toleranță: prețul are uneori y-ul mai mic cu 0,1–0,2 puncte.
        lines: list[tuple[float, dict]] = []
        for x, y, text in sorted(parts, key=lambda p: -p[1]):
            line = next((l for ly, l in lines if abs(ly - y) < 2.5), None)
            if line is None:
                line = defaultdict(str)
                lines.append((y, line))
            line[column(x)] += text
        for _, line in lines:
            rows.append([" ".join(line.get(i, "").split()) for i in range(4)])
    return rows


def pdf_date(reader: PdfReader) -> str:
    """Data documentului (CreationDate, ora României); dacă lipsește, data de azi."""
    raw = str((reader.metadata or {}).get("/CreationDate", ""))
    m = re.match(r"D:(\d{4})(\d{2})(\d{2})", raw)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return datetime.now(BUCHAREST).date().isoformat()


def build(pdf: bytes) -> dict:
    reader = PdfReader(io.BytesIO(pdf))
    rows = read_rows(reader)
    prices, seen, rejected = [], defaultdict(int), 0
    for name, size, category, price in rows:
        if name.lower().startswith(HEADER):
            continue
        if not name or not category or not PRICE.match(price):
            rejected += 1
            continue
        bani = int(price.replace(",", ""))
        if not 0 < bani <= MAX_PRICE_BANI:
            rejected += 1
            continue
        if category.lower() in EXCLUDED_CATEGORIES:
            continue
        base = f"{name}|{size}".lower()
        seen[base] += 1
        # Id stabil de la o zi la alta; produsele cu aceeași denumire și gramaj primesc un sufix.
        uid = hashlib.sha1(f"{base}|{seen[base]}".encode("utf-8")).hexdigest()[:12]
        prices.append({"id": uid, "name": name[:120], "size": size[:40], "category": category[:60], "priceBani": bani})

    total = len(prices) + rejected
    if total < MIN_ROWS or rejected > total * 0.05:
        raise SystemExit(f"Tabel neașteptat ({len(prices)} produse valide, {rejected} rânduri respinse): nu public nimic.")

    return {
        "format": 1,
        "supermarketId": "lidl",
        "priceDate": pdf_date(reader),
        "source": "Lidl România – Prețurile la zi (sortimentul permanent)",
        "sourceUrl": SOURCE_PAGE,
        "prices": prices,
    }


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("Folosire: python preturi_lidl.py <fisier.json> [pdf-local]")
    pdf = open(sys.argv[2], "rb").read() if len(sys.argv) > 2 else download(PDF_URL)
    data = build(pdf)
    with open(sys.argv[1], "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=0, separators=(",", ":"))
        f.write("\n")
    print(f"{len(data['prices'])} prețuri alimentare Lidl din {data['priceDate']} -> {sys.argv[1]}")


if __name__ == "__main__":
    main()
