# Quick start

1. Extract the application ZIP to a local folder. Open **Launch.cmd** in that folder.
2. Select **Try an example**. The M-4501 result includes the source revision, fluid and temperature.
3. Select a source to see the cited excerpt. **Preview page** renders a PDF page or image. **Open original** opens the original file. For CSV and XLSX, the source lists the row or cell location.
4. Select **Knowledge base** to open or create a data folder on the local SSD. Use **Import** to add files or approve a folder. Set the collection, equipment, revision and source language in **Filters** before importing if you want them applied as metadata. Supported sidecars can also supply metadata and verified facts.
5. Use **Notes** to save an entry with an author and tags. Use **History** to see saved versions. Keyword search sees a saved note immediately. Embeddings fill in the background when enabled.

## Models and search

The application selects **Hybrid** when the configured embedding model is installed, and **BM25** on a model-free installation. The default answer shows cited excerpts. If you need a particular edition, include it in the question, for example “in the French manual”. The **Source language** filter restricts all results to the selected language. Use **Structured facts** for recorded entries with units and conditions. **Mini summary** selects evidence across the first sources. **Section summary** caches a short extractive summary for the selected section.

To provision offline, extract the optional model ZIP to a staging folder and copy its `models` directory next to `Launch.cmd`. Keep the model ZIP with its own checksum inventory. Use **Settings** to select a different model or set a writable model folder. Choose **Generated answer** to run the selected GGUF. The displayed sources are available while an answer streams. A generated result can be withheld when its citation IDs or number strings fail validation. Verify the selected source and operating conditions before using a generated result.

The BM25 option stays available without model files. On an 8 GB machine, choose BM25 and turn off background embedding in **Settings** if memory is tight. **Advanced** shows raw rankings (weights and similarities) with per-stage times and opens the benchmark report.

## Diagnostics and recovery

If a scan imported with an older release has an empty excerpt, reimport its original file with its original metadata. The new importer recognizes wrapped paragraphs and stores their page regions. For a published library, reimport on its owning computer and publish a new snapshot. Use **Preview page** to check OCR readings such as decimal separators and temperature units against the scan.

- Desktop and backend logs are in `%LOCALAPPDATA%\TechnicalKnowledgeBase`. The pre-indexed demo is copied there on first launch.
- If a model download is interrupted, resume the selected model from **Settings**. An invalid SHA-256 discards the partial file. A model moved from a trusted pack is verified before the first load.
- For a damaged publication use **Knowledge base → Rollback**. For local notes use a previously created SQLite backup with **Restore** and keep the accompanying `objects` directory. A full publication includes permitted source objects.
- To reload a clean demo without affecting your current data, copy the release's `demo` folder to a separate local location and open that folder.
