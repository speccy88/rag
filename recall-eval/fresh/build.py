"""Prepare or verify the frozen follow-up retrieval corpus. Requires Python 3.11+."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import unicodedata
import urllib.request


HERE = Path(__file__).resolve().parent
PUBLIC = {
    "TMP117": {
        "url": "https://www.ti.com/lit/ds/symlink/tmp117.pdf",
        "sha256": "78212e91e478035a91165397a8de8a90bfc776759dc445243c033537f0c4b789",
        "family": "TI TMP117", "revision": "SNOSD82D", "language": "en", "equipment": ["TMP117"],
        "title": "TMP117 high-accuracy digital temperature sensor", "date": "2022-09-01",
        "retrieval_date": "2026-12-06", "issuer": "Texas Instruments",
    },
    "NT96": {
        "url": "https://www.inrs.fr/dam/inrs/CataloguePapier/HST/TI-NT-96.pdf",
        "sha256": "1380727543c0a9e18138d69a96e69d5b0fc311841aa6e953ff6ef2fbe2f059e6",
        "family": "INRS NT96", "revision": "HST 266", "language": "fr", "equipment": [],
        "title": "Mesure en temps réel du dioxyde de carbone dans les espaces de travail",
        "date": "2022-03-01", "retrieval_date": "2026-12-06", "issuer": "INRS",
    },
}

# Source, language group, physical page, section, single proof phrase, query.
PUBLIC_TASKS = [
    ("TMP117", "en_en", 26, "7.6.2", "equals 7.8125 m°C",
     "For the TMP117 temperature result described in section 7.6.2, what temperature increment does a one-count change represent?"),
    ("TMP117", "fr_en", 15, "7.4.3", "low-power shutdown mode",
     "Dans la description du mode ponctuel du TMP117, dans quel état la puce se retrouve-t-elle une fois la mesure terminée ?"),
    ("TMP117", "fr_en", 21, "7.5.3.1.2", "up to four devices",
     "Dans la section du TMP117 sur l’adresse du bus série, combien de composants peuvent partager le bus grâce à la broche d’adresse ?"),
    ("TMP117", "en_en", 20, "7.5.2", "reset value is 00",
     "According to the TMP117 pointer-register description in 7.5.2, which address does the pointer select after reset?"),
    ("NT96", "fr_fr", 3, "Encadré 2", "longueur d’onde spécifique de 4,26 µm",
     "Dans l’encadré de la note NT 96 sur le fonctionnement du capteur infrarouge, quelle bande est retenue pour le dioxyde de carbone ?"),
    ("NT96", "en_fr", 7, "Exemple d’un bureau", "distance d'environ 1,5 m",
     "How far from the worker’s desk did the INRS researchers put the two instruments in the single-office comparison?"),
    ("NT96", "en_fr", 5, "Vérification", "typiquement, de l’azote",
     "What gas does INRS note NT 96 identify as a typical choice when setting a CO2 sensor’s zero?"),
    ("NT96", "fr_fr", 4, "Choix du détecteur", "prises 2P+T 230 V",
     "D’après les questions pratiques avant l’achat d’un détecteur de CO₂ dans NT 96, quelle prise faut-il prévoir pour l’alimenter sur secteur ?"),
]

GROUP_LANG = {"en_en": "en", "en_fr": "en", "fr_fr": "fr", "fr_en": "fr", "mixed": "en"}


def sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def write(path, value):
    path.write_bytes((json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode())


def normal(value):
    chars = unicodedata.normalize("NFKD", value).casefold()
    return " ".join(re.findall(r"\w+", "".join(c for c in chars if not unicodedata.combining(c))))


def evidence(doc, section, proof, page=None):
    return {key: doc[key] for key in ("path", "sha256", "revision", "language")} | {
        "section": section, "page": page, "cell": None, "match_markers": [proof], "evidence_text": proof,
    }


def label(group, question, family, origin, kind, proofs):
    return dict(
        group=group, question_language=GROUP_LANG[group], response_language=GROUP_LANG[group],
        evidence_languages=sorted({p["language"] for p in proofs}), origin=origin, family=family,
        split="fresh", kind=kind, question=question, answerable=bool(proofs),
        required_evidence=proofs, expected_assertions=[p["evidence_text"] for p in proofs],
        scope={"include_superseded": False},
    )


def add_source(path, metadata, origin):
    write(path.with_name(path.name + ".tkb.json"), metadata)
    return metadata | {"path": path.relative_to(HERE).as_posix(), "sha256": sha(path), "origin": origin}


def notes():
    sources, labels = [], []
    for raw in (HERE / "authoring.txt").read_text(encoding="utf-8").split("%% ")[1:]:
        lines = raw.strip().splitlines()
        family, tag, rival, en_title, fr_title = lines[0].split(" | ")
        records = [line.split("|") for line in lines[1:]]
        proofs = {}
        for typ, lang, title, identifier in [
            ("E", "en", en_title, tag), ("F", "fr", fr_title, tag),
            ("D", None, rival, rival),
        ]:
            rows = [row for row in records if row[0] == typ]
            if typ == "D":
                body = rows[0][1]
                lang = "fr" if body.startswith(("Le ", "Sur ")) else "en"
                title = f"{rival} — " + ("cahier du poste voisin" if lang == "fr" else "adjacent station log")
                sections = [("Observations", body)]
            else:
                sections = [(row[1], row[2]) for row in rows]
            filename = f"{identifier.lower()}-{lang}.md"
            path = HERE / "sources" / filename
            path.parent.mkdir(exist_ok=True)
            body = "# " + title + "\n\n" + "\n\n".join(f"## {heading}\n\n{body}" for heading, body in sections)
            path.write_bytes((body + "\n").encode())
            source = add_source(path, {
                "title": title, "documentId": f"followup-{identifier}-{lang}", "family": family,
                "language": lang, "revision": "A", "date": "2026-10-15", "equipment": [identifier],
                "collection": "Evaluation records", "relativeSource": filename,
            }, "synthetic")
            sources.append(source)
            if typ in ("E", "F"):
                assert len(rows) == 2
                for key, (_, heading, body, proof) in zip("AB" if typ == "E" else "CD", rows, strict=True):
                    assert proof in body
                    proofs[key] = evidence(source, heading, proof)
        for row in records:
            if row[0] == "Q":
                _, group, keys, question = row
                required = [proofs[key] for key in keys.split(",")]
                labels.append(label(group, question, family, "synthetic",
                                    "multi_evidence" if len(required) > 1 else "technical_lookup", required))
            elif row[0] == "U":
                _, group, question = row
                labels.append(label(group, question, family, "synthetic", "unanswerable", []))
    return sources, labels


def download():
    (HERE / "public").mkdir(exist_ok=True)
    for key, fields in PUBLIC.items():
        target = HERE / "public" / f"{key}.pdf"
        if target.exists() and sha(target) == fields["sha256"]:
            continue
        part = target.with_suffix(".part")
        req = urllib.request.Request(fields["url"], headers={"User-Agent": "TechnicalKnowledgeBase-retrieval-evaluation/1.0"})
        with urllib.request.urlopen(req, timeout=60) as stream, part.open("wb") as output:
            while chunk := stream.read(262144):
                output.write(chunk)
        if sha(part) != fields["sha256"]:
            raise ValueError(f"Publisher PDF differs from the pinned {key} artifact: {sha(part)}")
        part.replace(target)


def public():
    public_docs, rows = {}, []
    for key, fields in PUBLIC.items():
        p = HERE / "public" / f"{key}.pdf"
        assert sha(p) == fields["sha256"], f"Run {__file__} --download"
        metadata = {k: fields[k] for k in ("language", "equipment", "family", "revision", "title", "date")}
        public_docs[key] = add_source(p, metadata | {
            "documentId": f"followup-public-{key}", "relativeSource": p.name, "collection": "Public documentation",
        }, "public") | fields | {
            "redistribution": "Local research copy. Download from publisher with the pinned SHA-256.",
        }
    for key, group, page, section, proof, question in PUBLIC_TASKS:
        doc = public_docs[key]
        rows.append(label(group, question, doc["family"], "public", "manual_lookup", [evidence(doc, section, proof, page)]))
    rows.extend([
        label("fr_en", "Quel est le prix d’achat en dollars canadiens payé par notre atelier pour les TMP117 en juillet 2024 ?",
              "TI TMP117", "public", "unanswerable", []),
        label("en_fr", "Who signed the commissioning record for our own workshop’s CO₂ monitor in the INRS study?",
              "INRS NT96", "public", "unanswerable", []),
    ])
    return list(public_docs.values()), rows


def prepare():
    if (HERE / "freeze.json").exists():
        raise SystemExit("Frozen labels already exist. Use --verify to check the sealed set.")
    s, q = notes()
    p, r = public()
    sources, labels = s + p, q + r
    for idx, entry in enumerate(labels, 1):
        entry["id"] = f"BLIND-{idx:03d}"
    write(HERE / "sources.json", sources)
    (HERE / "labels.jsonl").write_bytes(("".join(json.dumps(v, ensure_ascii=False) + "\n" for v in labels)).encode())
    inputs = ["sources.json", "labels.jsonl", "authoring.txt", "build.py"]
    for item in sources:
        inputs += [item["path"], item["path"] + ".tkb.json"]
    write(HERE / "freeze.json", {
        "format": 1, "frozen_local_date": "2026-12-06", "stage": "before candidate selection and scoring",
        "families": sorted({r["family"] for r in labels}), "queries": len(labels),
        "answerable": sum(r["answerable"] for r in labels),
        "source_count": len(sources), "inputs": {name: sha(HERE / name) for name in inputs},
    })


def verify(public_proof=False):
    freeze = json.loads((HERE / "freeze.json").read_text(encoding="utf-8"))
    for name, expected in freeze["inputs"].items():
        if sha(HERE / name) != expected:
            raise ValueError(f"Frozen input changed: {name}")
    labels = [json.loads(row) for row in (HERE / "labels.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(set(row["question"] for row in labels)) == len(labels) == freeze["queries"]
    original = json.loads((HERE.parents[1] / "corpus" / "splits.json").read_text(encoding="utf-8"))
    assert not set(freeze["families"]) & {f for families in original["families"].values() for f in families}
    sources = {r["path"]: r for r in json.loads((HERE / "sources.json").read_text(encoding="utf-8"))}
    pdfs = {}
    if public_proof:
        from pypdf import PdfReader
        for p in sources:
            if p.endswith(".pdf"):
                pdfs[p] = PdfReader(HERE / p)
    for row in labels:
        assert bool(row["required_evidence"]) == row["answerable"]
        for e in row["required_evidence"]:
            path = e["path"]
            assert all(e[k] == sources[path][k] for k in ("sha256", "language", "revision"))
            if path in pdfs:
                text = pdfs[path].pages[e["page"] - 1].extract_text()
            elif path.endswith(".md"):
                text = (HERE / path).read_text(encoding="utf-8")
            else:
                continue
            assert normal(e["evidence_text"]) in normal(text), f'{row["id"]} source marker absent in {path}'
    print(json.dumps({
        "sources": len(sources), "families": len(freeze["families"]), "questions": len(labels),
        "answerable": sum(r["answerable"] for r in labels),
        "positive_by_group": dict(Counter(r["group"] for r in labels if r["answerable"])),
        "public_page_proofs_checked": sum(len(r["required_evidence"]) for r in labels if r["origin"] == "public") if public_proof else 0,
        "files_verified": len(freeze["inputs"]), "labels_sha256": freeze["inputs"]["labels.jsonl"],
    }, indent=2))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--download", action="store_true", help="Fetch missing hash-pinned public PDFs.")
    cli.add_argument("--prepare", action="store_true", help="One-time authoring operation before candidate selection.")
    cli.add_argument("--verify", action="store_true", help="Verify all frozen input hashes and labels.")
    cli.add_argument("--public-proof", action="store_true", help="Also check public proof on actual PDF pages with pypdf.")
    args = cli.parse_args()
    if args.download:
        download()
    if args.prepare:
        prepare()
    if args.verify or args.public_proof:
        verify(args.public_proof)
