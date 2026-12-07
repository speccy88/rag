# Document storage and publication

The .NET 10 Windows backend owns the SQLite database on a local drive. It uses SQLite WAL for concurrent readers, foreign-key enforcement, short transactions and the Windows long-path VFS. SQLite online backup produces a closed rollback-mode database before packaging or transferring the result. `KnowledgeStore` refuses UNC or mapped network volumes as live database locations. A collection can reference approved originals on a local or UNC path. [SQLite WAL](https://www.sqlite.org/wal.html), [SQLite Backup API](https://www.sqlite.org/backup.html), [SQLite Windows VFS](https://www.sqlite.org/vfs.html).

## Native dependencies

| Dependency | Pinned version | License and use |
| --- | --- | --- |
| Microsoft.Data.Sqlite | 10.0.12 | MIT, SQLite ADO.NET backend. [NuGet package](https://www.nuget.org/packages/Microsoft.Data.Sqlite/10.0.12) |
| SQLitePCLRaw | 2.1.12 | Apache-2.0 wrapper and public-domain SQLite engine. The Windows test resolved SQLite 3.53.3 with FTS5. The `e_sqlite3.dll` runtime accompanies the package. [Wrapper](https://github.com/ericsink/SQLitePCL.raw), [SQLite public domain notice](https://www.sqlite.org/copyright.html) |
| PdfPig | 0.1.16 | Apache-2.0. Native-text PDF extraction, bookmarks, physical page indices, PDF page-label number trees and glyph geometry. [Pinned source](https://github.com/UglyToad/PdfPig/tree/v0.1.16) |
| PDFtoImage | 5.4.0 | MIT. Rasterizes pages locally with the `pdfium.dll` Windows asset from bblanchon.PDFium.Win32 152.0.7961 and `libSkiaSharp.dll` from SkiaSharp 4.150.1. SkiaSharp is MIT with native notices. PDFium uses a BSD-style license and includes third-party notices. [PDFtoImage](https://github.com/sungaila/PDFtoImage), [PDFium notice](https://pdfium.googlesource.com/pdfium/+/main/LICENSE), [SkiaSharp license](https://github.com/mono/SkiaSharp/blob/main/LICENSE.md) |
| HtmlAgilityPack | 1.13.1 | MIT. Offline HTML text parser. [NuGet package](https://www.nuget.org/packages/HtmlAgilityPack/1.13.1) |
| Tesseract | 5.4.0.20240606 on the test machine | Apache-2.0 upstream. The local executable is used with `eng`, `fra` or `eng+fra`, two OpenMP threads and a 120-second per-page deadline. Tesseract and the language files can be supplied under `ocr` in the release. [Upstream release](https://github.com/tesseract-ocr/tesseract/releases/tag/5.4.0), [Tesseract user manual](https://tesseract-ocr.github.io/tessdoc/Command-Line-Usage.html) |

The checked-in NuGet locks record hashes and the complete managed/native dependency graph. Extraction runs independently of Office. The benchmark's SQLite extension DLLs are separate from runtime dependencies.

## Ingestion and evidence

- TXT, Markdown and saved HTML preserve paragraphs and headings. Saved HTML is read without loading resources and excludes script, style, iframe, object and template elements. Markdown retains heading paths.
- PDFs retain physical page numbers, available `/PageLabels`, available bookmark paths and native-text glyph boxes when the extracted block maps back to the glyph stream. PDFs with fewer than 24 alphanumeric native characters on a page are candidates for OCR. The page preview uses PDFium with bounded output dimensions. The legacy synthetic PDF comparison in `corpus/evidence/` measures native text versus Docling on the documented subset.
- DOCX retains Office XML paragraph order, recognized heading styles, explicit page breaks, table rows and the footnote text part. Written page breaks describe document structure. Rendered Word pagination depends on layout and fonts.
- XLSX reads the Office XML worksheets, shared/inline strings and merged-cell spans. A row excerpt keeps the sheet name, row range, column headers and raw cell text. Formula cells show the formula and cached raw value when present. The parser reads raw spreadsheet values and does not implement Excel's rendering or calculation engine.
- CSV uses a quoted-field parser, with comma/semicolon selected from the header. It combines the header and raw field in each displayed row.
- Scanned pages and images use local OCR where provisioned. The release explicitly requests TSV using the Tesseract output setting. It groups words by Tesseract block and paragraph, bounds long regions at word boundaries, and preserves the enclosing box for preview. The PDF/image extraction fingerprint triggers the new path on reimport. Image previews rely on the supported native image codec and are bounded to 16 megapixels. OCR text can confuse similar glyphs, thin separators and small numeric text. Use the original when a precise OCR-derived number requires verification. [Tesseract 5.4.0 TSV setting](https://github.com/tesseract-ocr/tesseract/blob/5.4.0/tessdata/configs/tsv)
- The physical PDF preview and any supplied figure metadata are available for evidence. Graph measurements come from explicit facts or a human-verified sidecar, where available. An axes-only annotation cannot support a numeric curve value.

Raw extraction, normalized FTS text, source offsets, file hash, original filename, revision metadata and optional raw figure annotations are stored together. Named revisions from the same document and collection share a document identity. Newer active dates supersede older revisions. Exact explicit revision filter includes historical sources. A reimport uses source SHA-256 plus parser/availability and metadata fingerprints. Same-content metadata reimports can reuse raw extraction. File moves are detected within the same collection from an unambiguous SHA-256 when the prior path disappeared. A successful logical deletion removes searchable/derived rows by foreign keys or hides a published item with a local tombstone. Managed content objects remain on disk for backup and active readers.

## Structured facts and source mappings

Place an optional `<filename.ext>.tkb.json` beside a file being imported. Top-level `title`, `language`, `documentId`, `family`, `revision`, `date` (`YYYY-MM-DD`), `collection`, `equipment` (a string or array), `superseded` and `relativeSource` supply import metadata. Supply values in their original notation and include the exact operating conditions. Example fact and figure entries are under `corpus/synthetic/`. A useful fact record supplies `key`, `value`, `unit`, `conditions`, `equipment`, `verification`, `aliases` and physical `page`, `section`, or sheet-qualified `cell`. An annotation can keep `title`, `page`, `section`, `axes`, `series`, `verification` and other provenance fields. Sidecars are supplied by the operator or fixture generator, so their verification status remains explicit.

The FTS5 tokenizer uses Unicode normalization and diacritic-aware matching, with weighted title, equipment, body and section fields. User terms become quoted parameter values. BM25 is sorted with lower scores first. Identifier keys normalize Unicode compatibility and casing. Similar tags such as `M-4501` and `M-450I` stay distinct. Search, facts and vector candidates receive collection and revision filters before the backend reads results into the answering layer. [FTS5 full-text query, Unicode tokenizer and ranking documentation](https://www.sqlite.org/fts5.html).

Stored embeddings are FP32 little-endian vector windows with an ordinal and an exact engine/model/tokenizer/preprocessing fingerprint. The table checks dimensions by fingerprint; access scope and active revisions determine eligible rows. Superseded and replaced revisions cannot retain active cached results. Read-only snapshots contain embeddings created by the publisher. To add an embedding model to a previously published corpus, generate matching vectors on the publisher and export a new snapshot. Local imports and notes can be embedded by the receiver.

## Publish, activate, recover

1. Import authorized content into a local knowledge base. Copy originals when redistribution is allowed. For externally maintained originals, set `CopyOriginal=false`, supply `RelativeSource` and configure a collection root on the receiver.
2. Export a publication directory to a new destination using the application snapshot entry point. The snapshot contains `knowledge.sqlite`, `manifest.json` and the declared `objects/` files. The manifest lists schema version, vector fingerprints, and SHA-256 digests. Notes and other local user state stay in the writable database.
3. Copy the complete directory to the receiver, or pass its UNC path for staging to local disk. Activation validates the hashes, database/foreign-key integrity, declared portable paths, and vector dimensions and fingerprints. The host switches `active.json` only after that succeeds. Derived vector records live inside SQLite, so this format has no external vector sidecar.
4. Roll back through the application if necessary. Prior version directories stay in `publications/` so active readers can finish. Copy the local DB with online backup and preserve any managed `objects/` alongside it before removing a version or retiring a base. A database-only backup preserves rows and paths. Transfer snapshots carry the declared original bytes.

Use collection allow-lists for curated sharing. A crawler or backend credential's access to a source folder does not grant collection recipients the same access. Restore only authorized backups and activate snapshots received from a trusted publisher. Snapshot hashes detect changes against the manifest; preserve the manifest via a trusted transfer channel.

## Repeatable storage acceptance

```powershell
dotnet run --project tests/Storage.WindowsTests --configuration Release -- artifacts/storage corpus/synthetic
dotnet run --project tests/Storage.WindowsTests --configuration Release -- artifacts/storage corpus/synthetic .work/vector-native
```

The second invocation adds a .NET-provider load test for the three pinned extension artifacts from `experiments/vector/measure.py`. Generate the corpus reliability fixtures before running PDF page-label and encryption checks. The harness leaves raw JSONL, imported file outcomes, native preview images and individual temporary test directories under `artifacts/storage`. The storage tests exercise Windows filesystem, native SQLite/provider and native rendering. WPF UI and network identity acceptance are in the separate release acceptance report.

Collection-relative source relocation and a read-only original were exercised locally. Live SMB access and an abrupt host restart during an active publication are outside this storage run. The cancelled and tampered staged publication tests verify the prior pointer survives those failures.
