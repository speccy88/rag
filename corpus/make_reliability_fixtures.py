"""Create local malformed, encrypted and Unicode-path acceptance fixtures."""

import argparse
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.constants import PageLabelStyle
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parent
FIXTURE_PASSWORD = "warehouse-test-only"


def write_bookmarked_pdf(path):
    memory = BytesIO()
    printout = canvas.Canvas(memory, invariant=True)
    printout.drawString(45, 760, "Introduction — Capteur U-4421 et registre de l’atelier.")
    printout.drawString(45, 55, "i")
    printout.showPage()
    printout.drawString(45, 760, "Étalonnage de la pompe — Pression de contrôle de 7,1 bar.")
    printout.drawString(45, 55, "Annex-7")
    printout.showPage()
    printout.save()

    output = PdfWriter()
    for page in PdfReader(memory).pages:
        output.add_page(page)
    output.set_page_label(0, 0, style=PageLabelStyle.LOWERCASE_ROMAN, start=1)
    output.set_page_label(1, 1, style=PageLabelStyle.DECIMAL, prefix="Annex-", start=7)
    parent = output.add_outline_item("Guide d’atelier", 0)
    output.add_outline_item("Introduction", 0, parent=parent)
    chapter = output.add_outline_item("Annexes", 1, parent=parent)
    output.add_outline_item("Étalonnage de la pompe", 1, parent=chapter)
    output.write(path)
    written = PdfReader(path)
    assert written.page_labels == ["i", "Annex-7"]
    assert written.outline[1][2][0].title == "Étalonnage de la pompe"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "derived" / "reliability")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)

    source = ROOT / "synthetic" / "transfer R2 fr.pdf"
    encrypted = args.output / "archive chiffrée.pdf"
    pdf = PdfWriter()
    pdf.add_page(PdfReader(source).pages[0])
    pdf.encrypt(FIXTURE_PASSWORD)
    pdf.write(encrypted)
    assert PdfReader(encrypted).is_encrypted

    (args.output / "manuel illisible.pdf").write_bytes(b"%PDF-1.7\nbroken fixture\n")
    (args.output / "image illisible.png").write_bytes(b"truncated fixture\n")
    (args.output / "Réglage été à Québec 2025.txt").write_text(
        "Poste U-4421. Le seuil d’arrêt relevé est de 7,1 bar à 20 °C.\n", encoding="utf-8", newline="\n")
    write_bookmarked_pdf(args.output / "repères de pagination.pdf")
    print(f"Wrote acceptance fixtures to {args.output}")


if __name__ == "__main__":
    main()
