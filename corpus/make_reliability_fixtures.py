"""Create local malformed, encrypted and Unicode-path acceptance fixtures."""

import argparse
from pathlib import Path

from pypdf import PdfReader, PdfWriter

ROOT = Path(__file__).resolve().parent
FIXTURE_PASSWORD = "warehouse-test-only"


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
    print(f"Wrote acceptance fixtures to {args.output}")


if __name__ == "__main__":
    main()
