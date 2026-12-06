using System.Diagnostics;
using System.Globalization;
using System.Text.Json;
using Microsoft.Data.Sqlite;
using TechnicalKnowledgeBase.Storage;

var artifacts = Path.GetFullPath(args.ElementAtOrDefault(0) ?? "artifacts/storage");
var corpus = Path.GetFullPath(args.ElementAtOrDefault(1) ?? "corpus/synthetic");
Directory.CreateDirectory(artifacts);
var run = Path.Combine(artifacts, "run-" + Guid.NewGuid().ToString("N"));
var originals = Path.Combine(run, "Sources français et anglais");
var store = new KnowledgeStore(Path.Combine(run, "Local DB"));
var receivedPath = Path.Combine(run, "Installed from a different path", "Nouvelle base");
var receiver = new KnowledgeStore(receivedPath);
Directory.CreateDirectory(originals);
var results = new List<object>();
var previousCulture = CultureInfo.CurrentCulture;
CultureInfo.CurrentCulture = CultureInfo.GetCultureInfo("fr-CA");
var enDemo = "demo-atelier-r2.en.md";
var frDemo = "demo-atelier-r2.fr.md";
var obsoleteDemo = "demo-atelier-r1.fr.md";
var adjacentDemo = "demo-registre.md";
var chartName = "booster courbe-chart.pdf";
SearchHit? chartHit = null;
NoteRecord? note = null;
NoteRecord? removedNote = null;

Test("FTS5 and provider", () =>
{
    using var db = new SqliteConnection("Data Source=:memory:");
    db.Open();
    using var command = db.CreateCommand();
    command.CommandText = "select sqlite_version() || ' fts5=' || sqlite_compileoption_used('ENABLE_FTS5')";
    var version = (string)command.ExecuteScalar()!;
    Assert(version.EndsWith("fts5=1"), version);
    return version;
});

Test("Schema 1 migration and WAL", () =>
{
    var migratedPath = Path.Combine(run, "Migration");
    new KnowledgeStore(migratedPath).VerifyIntegrity();
    var dbPath = Path.Combine(migratedPath, "knowledge.sqlite");
    using (var db = new SqliteConnection(new SqliteConnectionStringBuilder { DataSource = dbPath, Pooling = false }.ToString()))
    {
        db.Open();
        using var command = db.CreateCommand();
        command.CommandText = "ALTER TABLE facts DROP COLUMN cell; ALTER TABLE facts DROP COLUMN page; ALTER TABLE facts DROP COLUMN section; PRAGMA user_version=1;";
        command.ExecuteNonQuery();
    }
    new KnowledgeStore(migratedPath).VerifyIntegrity();
    using var validation = new SqliteConnection(new SqliteConnectionStringBuilder { DataSource = dbPath, Pooling = false }.ToString());
    validation.Open();
    using var check = validation.CreateCommand();
    check.CommandText = "SELECT (SELECT user_version FROM pragma_user_version) || '/' || (SELECT journal_mode FROM pragma_journal_mode)";
    var status = (string)check.ExecuteScalar()!;
    Assert(status == "2/wal", "schema upgraded and WAL active");
    return status;
});

var libraries = args.ElementAtOrDefault(2);
if (libraries is not null)
    Test("Pin-verified extension DLLs load in the application SQLite provider", () =>
    {
        var paths = new[] { (File: "vec0.dll", Info: "vec_version()"), (File: "vector.dll", Info: "vector_version() || ' ' || vector_backend()"),
            (File: "vectorlite.dll", Info: "vectorlite_info()") };
        var versions = new Dictionary<string, string>();
        foreach (var entry in paths)
        {
            using var db = new SqliteConnection("Data Source=:memory:");
            db.Open();
            db.LoadExtension(Path.GetFullPath(Path.Combine(libraries, entry.File)));
            using var query = db.CreateCommand();
            query.CommandText = "SELECT " + entry.Info;
            versions[entry.File] = (string)query.ExecuteScalar()!;
        }
        return versions;
    });

Test("Bilingual Markdown, dates, revision and escaped keyword syntax", () =>
{
    foreach (var path in new[] { frDemo, obsoleteDemo, enDemo, adjacentDemo })
        Assert(store.Import(Path.Combine(corpus, path), new()).Status == "indexed", path);
    var french = store.Search("pression de service nominale M-4501", new(Language: "fr", Since: "2025-01-01"));
    Assert(french.Any(hit => hit.Text.Contains("5,4 bar", StringComparison.Ordinal)), "French decimal comma and date filter");
    var historical = store.Search("pression M-4501", new(Revision: "R1", Language: "fr"));
    Assert(historical.Any(hit => hit.Superseded && hit.Revision == "R1"), "explicit R1 opens archived revision");
    Assert(store.Search("Pression M-4501", new(Language: "fr")).All(hit => !hit.Superseded), "default revision filtering");
    var safe = store.Search("M-4501 \" OR * NEAR(pression)", new(Equipment: "M-4501"));
    Assert(safe.All(hit => hit.Equipment.Contains("M-4501")), "equipment filter parameter");
    Assert(french.Any(hit => hit.Excerpt.Contains('⟦')), "FTS evidence highlighting");
    return new { french = french[0].Excerpt, historical = historical[0].Excerpt, safe = safe.Count };
});

Test("Exact fact identity distinguishes digit 1 from letter I and preserves quantities", () =>
{
    var facts = store.LookupFacts("What is the nominal service pressure of M-4501?", new(Language: "en"));
    Assert(facts.Any(fact => fact.Value == "5.4" && fact.Unit == "bar" && fact.Verification == "verified"), "named fact");
    var storeFacts = store.LookupFacts("M-4501 bay", new());
    var nearFacts = store.LookupFacts("M-450I bay", new());
    Assert(storeFacts.Any(fact => fact.Value == "3") && storeFacts.All(fact => fact.Equipment == "M-4501"), "exact M-4501");
    Assert(nearFacts.Any(fact => fact.Value == "1") && nearFacts.All(fact => fact.Equipment == "M-450I"), "exact M-450I");
    return new { facts, storeFacts, nearFacts };
});

Test("Unlisted collection denies excerpts, vectors, facts and source", () =>
{
    var chart = store.Search("M-4501", new()).First();
    var allowed = new SearchOptions(AllowedCollections: ["inaccessible"]);
    Assert(store.Search("M-4501", allowed).Count == 0 && store.GetSemanticCandidates(allowed).Count == 0 && store.GetVectors(allowed, "any").Count == 0, "prefiltered retrieval");
    Assert(store.LookupFacts("M-4501 bay", allowed).Count == 0 && store.GetSource(chart.AnchorId, allowed.AllowedCollections) is null &&
        store.RenderPreview(chart.AnchorId, allowed.AllowedCollections) is null, "protected facts and source");
    Assert(store.ListCollections([]).Count == 0, "empty allowed collections denies all");
    return "No evidence was returned for the denied collection.";
});

Test("Native parsers for every format in synthetic corpus", () =>
{
    var files = Directory.EnumerateFiles(corpus).Where(path => KnowledgeStore.SupportedExtensions.Contains(Path.GetExtension(path)))
        .OrderBy(path => path, StringComparer.Ordinal).ToArray();
    var imported = files.Select(path => store.Import(path, new())).ToArray();
    var failed = imported.Where(record => record.Status == "failed").ToArray();
    File.WriteAllText(Path.Combine(run, "imports.json"), JsonSerializer.Serialize(imported, new JsonSerializerOptions { WriteIndented = true }));
    Assert(failed.Length == 0, string.Join("\n", failed.Select(record => record.Filename + ": " + record.Message)));
    var ocr = imported.Where(result => result.Status == "ocr-indexed").ToArray();
    Assert(ocr.Any(result => result.Filename.EndsWith(".png", StringComparison.Ordinal)) && ocr.Any(result => result.Filename.EndsWith(".pdf", StringComparison.Ordinal)), "native Tesseract OCR for image and scanned PDF");
    return imported.GroupBy(result => (Path.GetExtension(result.Filename), result.Status)).Select(group => new { group.Key.Item1, group.Key.Status, count = group.Count() });
});

Test("Cell anchors preserve formula/cache and link to original spreadsheet", () =>
{
    var xlsx = store.Search("D-7531 temperature", new(DocumentType: "xlsx", Equipment: "D-7531"));
    Assert(xlsx.Any(hit => hit.Cell?.Contains("Readings!", StringComparison.Ordinal) == true && hit.Text.Contains("-21", StringComparison.Ordinal)), "sheet coordinate and negative number");
    var xFact = store.LookupFacts("D-7531 temperature", new(DocumentType: "xlsx")).FirstOrDefault();
    var cFact = store.LookupFacts("D-7531 température", new(DocumentType: "csv")).FirstOrDefault();
    Assert(xFact is { Value: "-21", Cell: "Readings!B6" } && cFact is { Value: "-21", Cell: "B6" }, "pinpoint sheet and CSV facts");
    var formula = store.GetSemanticCandidates(new(DocumentType: "xlsx", Equipment: "D-7531")).FirstOrDefault(candidate => candidate.Text.Contains("[cached:", StringComparison.Ordinal) || candidate.Text.Contains("[no cached value]", StringComparison.Ordinal));
    Assert(formula != null, "explicit formula and cache state");
    return new { xFact, cFact, formula = formula?.Hit.Text };
});

Test("Native rasterized PDF page, OCR image and chart metadata", () =>
{
    chartHit = store.Search("V-4711 vibration curve", new(DocumentType: "pdf", Equipment: "V-4711", Limit: 50))
        .FirstOrDefault(hit => hit.Page == 2 && hit.Language == "mixed" && store.GetSource(hit.AnchorId)?.Filename == chartName);
    Assert(chartHit is not null, "physical PDF figure page");
    var source = store.GetSource(chartHit!.AnchorId)!;
    Assert(source.FigureJson?.Contains("axes", StringComparison.Ordinal) == true && source.Page == 2, "figure annotations");
    var png = store.RenderPreview(chartHit.AnchorId);
    Assert(png is { Length: > 30 } && png.AsSpan(0, 8).SequenceEqual(new byte[] { 137, 80, 78, 71, 13, 10, 26, 10 }), "PDFium PNG");
    File.WriteAllBytes(Path.Combine(artifacts, "pdf-page-preview.png"), png!);
    var imageHit = store.Search("Surpresseur", new(DocumentType: "png", Equipment: "V-4711")).First();
    var image = store.GetSource(imageHit.AnchorId)!;
    Assert(image.BoundsJson is not null && image.Status == "ocr-indexed", "TSV bounding boxes survive ingestion");
    File.WriteAllBytes(Path.Combine(artifacts, "ocr-image-preview.png"), store.RenderPreview(imageHit.AnchorId)!);
    var fact = store.LookupFacts("V-4711 nominal pressure", new(DocumentType: "pdf", Language: "en")).FirstOrDefault();
    Assert(fact is { Value: "5.2", Page: 1 }, "verified PDF figure fact page mapping");
    return new { source.Filename, source.Page, previewBytes = png!.Length, ocr = image.BoundsJson, fact };
});

Test("PDF printed labels and outline paths are distinct from physical pages", () =>
{
    var source = Path.GetFullPath(Path.Combine(corpus, "..", "derived", "reliability", "repères de pagination.pdf"));
    if (!File.Exists(source)) return new { status = "fixture-unavailable" };
    var imported = store.Import(source, new(Collection: "Pagination", Language: "fr"));
    Assert(imported.Status == "indexed", "numbered PDF input");
    var first = store.Search("Capteur U-4421", new(Collection: "Pagination")).First();
    var second = store.Search("Pression de contrôle de 7,1 bar", new(Collection: "Pagination")).First();
    Assert(first is { Page: 1, PrintedPage: "i" } && second is { Page: 2, PrintedPage: "Annex-7" }, "physical and printed page values");
    Assert(second.Section.Contains("Étalonnage de la pompe", StringComparison.Ordinal), "bookmark path");
    return new { firstPrinted = first.PrintedPage, secondPrinted = second.PrintedPage, second.Section };
});

Test("Incremental duplicate, Unicode long path rename, metadata, modification and deletion", () =>
{
    var longPath = Path.Combine(originals, new string('e', 98), new string('j', 98), "edition longue de Québec");
    Directory.CreateDirectory(longPath);
    var path = Path.Combine(longPath, "fiche étalonnage α.txt");
    File.WriteAllText(path, "La capacité unique pour B-1425 est 92,8 µF.");
    var options = new ImportOptions(Equipment: "B-1425", Language: "fr");
    var first = store.Import(path, options);
    var originalHit = store.Search("B-1425", new(Equipment: "B-1425")).Single();
    var version = store.IndexVersion;
    Assert(store.Import(path, options).Status == "unchanged" && store.IndexVersion == version, "unchanged file fingerprint");
    var newName = Path.Combine(longPath, "fiche étalonnage α renommée.txt");
    File.Move(path, newName);
    var rename = store.Import(newName, options);
    var renamed = store.GetSource(originalHit.AnchorId);
    Assert(rename.DocumentId == first.DocumentId && renamed?.Filename == Path.GetFileName(newName), "stable anchor on rename");
    var updated = store.Import(newName, options with { Title = "Métadonnées corrigées" });
    Assert(updated.Hash == first.Hash && store.Search("B-1425", new(Equipment: "B-1425")).Single().Title == "Métadonnées corrigées", "metadata-only change");
    File.WriteAllText(newName, "La capacité mise à jour est 98,7 µF.");
    Assert(store.Import(newName, options).Hash != first.Hash && store.Search("B-1425", new(Equipment: "B-1425")).Single().Text.Contains("98,7"), "replacement evidence");
    Assert(store.DeleteDocument(first.DocumentId) && store.Search("B-1425", new(Equipment: "B-1425")).Count == 0, "deletion invalidation");
    return new { pathLength = newName.Length, first.DocumentId, first.Hash, updated.Status };
});

Test("Notes immediate keyword search, edit, nominal conflict and history", () =>
{
    note = receiver.SaveNote(new("Registre d’appoint", "Calibré le couplemètre à 3,7 N·m", Author: "Renée", Language: "fr", Equipment: "R-7762", Tags: ["étalonnage"]));
    removedNote = receiver.SaveNote(new("Obsolescence unique", "Supprimé avant publication"));
    Assert(receiver.Search("couplemètre", new()).Any(hit => hit.DocumentId == note.Id), "immediate synchronous FTS");
    note = receiver.SaveNote(new(note.Title, "Calibré le couplemètre à 3,9 N·m", note.Id, note.Author, note.Language, note.Collection, note.Equipment, note.Tags, 1));
    Throws<InvalidOperationException>(() => receiver.SaveNote(new(note.Title, "new draft", note.Id, ExpectedVersion: 1)));
    Assert(receiver.ListNoteHistory(note.Id).Count == 2 && receiver.ListNotes().Any(item => item.Author == "Renée"), "revision history/author");
    Assert(receiver.DeleteNote(removedNote.Id) && receiver.Search("Obsolescence", new()).Count == 0, "note deletion");
    return new { note.Author, note.Version, history = receiver.ListNoteHistory(note.Id).Count };
});

Test("Bad PDF and bad image isolated; cancellation leaves no incomplete commit", () =>
{
    var badPdf = Path.Combine(originals, "PDF illisible.pdf");
    var badImage = Path.Combine(originals, "OCR illisible.png");
    File.WriteAllText(badPdf, "bad PDF bytes");
    File.WriteAllText(badImage, "bad PNG bytes");
    var first = store.Import(badPdf, new());
    var second = store.Import(badImage, new());
    Assert(first.Status == "failed" && second.Status == "failed", "isolated failures");
    var encryptedPath = Path.GetFullPath(Path.Combine(corpus, "..", "derived", "reliability", "archive chiffrée.pdf"));
    string? encryptedStatus = null;
    if (File.Exists(encryptedPath))
    {
        var encrypted = store.Import(encryptedPath, new());
        encryptedStatus = encrypted.Status + ": " + encrypted.Message;
        Assert(encrypted.Status == "failed", "encrypted input fails per file");
    }
    using var cancelled = new CancellationTokenSource();
    cancelled.Cancel();
    var previous = store.IndexVersion;
    Throws<OperationCanceledException>(() => store.Import(Path.Combine(corpus, enDemo), new(), cancelled.Token));
    Assert(store.IndexVersion == previous, "cancelled operation has no commit");
    return new { first.Message, failedImage = second.Message, encrypted = encryptedStatus ?? "fixture unavailable" };
});

Test("Vector fingerprint, window offsets, stale text and dimension checks", () =>
{
    var candidate = store.GetSemanticCandidates(new(Equipment: "M-4501")).First();
    store.SaveVectorBatch(candidate.Hit.AnchorId, "fixture:normalized-f32-3d:v1", [[1f, 0f, 0f], [0f, 1f, 0f]], candidate.Text);
    store.SaveVectorBatch(candidate.Hit.AnchorId, "fixture:normalized-f32-3d:v1", [[0f, 0f, 1f]], "outdated source excerpt");
    Throws<InvalidDataException>(() => store.SaveVector(candidate.Hit.AnchorId, "fixture:normalized-f32-3d:v1", [1f, 0f]));
    var values = store.GetVectors(new(Equipment: "M-4501"), "fixture:normalized-f32-3d:v1");
    Assert(values.Count == 2 && values[1].Ordinal == 1 && values[1].Values[1] == 1, "retained both windows");
    Assert(store.GetVectors(new(AllowedCollections: []), "fixture:normalized-f32-3d:v1").Count == 0 && store.GetVectors(new(), "other-model").Count == 0, "filter and profile isolation");
    return new { windows = values.Count, dimensions = values[0].Values.Length };
});

Test("Consistent SQLite backup/restore and foreign key checks", () =>
{
    var backup = Path.Combine(run, "backup.sqlite");
    receiver.Backup(backup);
    receiver.SaveNote(new("After backup", "This note was created after the backup."));
    receiver.Restore(backup);
    receiver.VerifyIntegrity();
    Assert(receiver.ListNotes().Count == 1 && receiver.ListNotes().Single().Id == note?.Id, "restored previous SQLite image");
    return new FileInfo(backup).Length;
});

Test("Collection-relative original hash verification", () =>
{
    var input = Path.Combine(originals, "read-only source.txt");
    File.WriteAllText(input, "Mapped read-only original for U-4421 at 7,1 bar.");
    File.SetAttributes(input, FileAttributes.ReadOnly);
    try
    {
        var key = "Mapped documents";
        var publisher = new KnowledgeStore(Path.Combine(run, "Mapped owner"));
        publisher.Import(input, new(Collection: key, CopyOriginal: false, RelativeSource: Path.GetFileName(input)));
        var match = publisher.Search("Mapped read-only", new(Collection: key)).Single();
        var archive = Path.Combine(run, "Mapped bundle");
        publisher.CreateSnapshot(archive);
        var mapped = new KnowledgeStore(Path.Combine(run, "Mapped recipient"), new(SourceRoots: new Dictionary<string, string> { [key] = originals }));
        mapped.ActivateSnapshot(archive);
        Assert(mapped.GetSource(match.AnchorId)?.Path == input, "hash matches source from receiving machine mapping");
        File.SetAttributes(input, FileAttributes.Normal);
        File.WriteAllText(input, "New bytes with the same name.");
        Assert(mapped.GetSource(match.AnchorId)?.Path.Length == 0, "changed originals cannot satisfy an old citation");
        return new { path = input, expected = match.AnchorId };
    }
    finally { File.SetAttributes(input, FileAttributes.Normal); }
});

Test("Portable publication, CRC-like hash rejection, rollback, tombstones and local notes", () =>
{
    var firstSnapshot = Path.Combine(run, "Export v1");
    var secondSnapshot = Path.Combine(run, "Export v2");
    var thirdSnapshot = Path.Combine(run, "Export v3");
    var manifest = store.CreateSnapshot(firstSnapshot);
    Throws<InvalidDataException>(() => receiver.ActivateSnapshot(firstSnapshot, new HashSet<string> { "wrong-model" }));
    receiver.ActivateSnapshot(firstSnapshot);
    Assert(receiver.GetSource(chartHit!.AnchorId)?.Path.StartsWith(receivedPath, StringComparison.OrdinalIgnoreCase) == true, "portable citation under different hierarchy");
    Assert(receiver.RenderPreview(chartHit.AnchorId) is { Length: > 100 }, "portable preview works");
    Assert(receiver.ListNotes().Single().Id == note?.Id && receiver.ListNotes().All(item => item.Id != removedNote?.Id), "local note changes remain");
    var parameter = new SearchOptions(Equipment: "M-4501");
    Task.WaitAll(Enumerable.Range(0, 4).Select(_ => Task.Run(() => Assert(receiver.Search("M-4501", parameter).Count > 0, "concurrent reader"))).ToArray());
    var publishedDocument = chartHit.DocumentId;
    Assert(receiver.DeleteDocument(publishedDocument), "delete published item adds local tombstone");
    Assert(receiver.GetSource(chartHit.AnchorId) is null, "published source hidden immediately");
    var newDocument = Path.Combine(originals, "new in v2.txt");
    File.WriteAllText(newDocument, "Independent revision for publication v2.");
    store.Import(newDocument, new());
    store.CreateSnapshot(secondSnapshot);
    using (var cancelled = new CancellationTokenSource())
    {
        cancelled.Cancel();
        Throws<OperationCanceledException>(() => receiver.ActivateSnapshot(secondSnapshot, ct: cancelled.Token));
    }
    Assert(receiver.ListNotes().Single().Id == note?.Id, "interrupted staging leaves prior state");
    var concurrent = Task.Run(() =>
    {
        for (var iteration = 0; iteration < 15; iteration++)
            Assert(receiver.Search("M-4501", parameter).Count > 0, "concurrent publication reader retains prior evidence");
    });
    receiver.ActivateSnapshot(secondSnapshot);
    concurrent.GetAwaiter().GetResult();
    Assert(receiver.Search("Independent revision for publication", new()).Any(hit => hit.Text.Contains("publication v2")), "new pointer serves v2");
    Assert(receiver.GetSource(chartHit.AnchorId) is null && receiver.ListNotes().Single().Id == note?.Id, "tombstone and notes survive v2 activation");
    File.WriteAllText(newDocument, "Independent revision for publication v3.");
    store.Import(newDocument, new());
    store.CreateSnapshot(thirdSnapshot);
    var corruptFile = Path.Combine(thirdSnapshot, "knowledge.sqlite");
    using (var file = File.Open(corruptFile, FileMode.Append)) file.WriteByte(0x5a);
    Throws<IOException>(() => receiver.ActivateSnapshot(thirdSnapshot));
    Assert(receiver.GetSource(chartHit.AnchorId) is null, "tombstone supersedes publication");
    var reopened = new KnowledgeStore(receivedPath);
    Assert(reopened.ListNotes().Single().Id == note?.Id && reopened.GetSource(chartHit.AnchorId) is null, "pointer and overlay reopen");
    Assert(reopened.RollbackSnapshot() && reopened.Search("M-4501", parameter).Count > 0 &&
        reopened.Search("Independent revision for publication", new()).All(hit => !hit.Text.Contains("publication v2")), "rollback to v1");
    reopened.VerifyIntegrity();
    return new { manifest.SchemaVersion, files = manifest.Files.Count, manifest.VectorFingerprints };
});

CultureInfo.CurrentCulture = previousCulture;
File.WriteAllLines(Path.Combine(artifacts, "acceptance.jsonl"), results.Select(result => JsonSerializer.Serialize(result)));
File.WriteAllLines(Path.Combine(run, "acceptance.jsonl"), results.Select(result => JsonSerializer.Serialize(result)));
Environment.ExitCode = results.OfType<TestResult>().Any(result => result.Result == "fail") ? 1 : 0;

void Test(string name, Func<object?> work)
{
    var watch = Stopwatch.StartNew();
    try
    {
        var detail = work();
        results.Add(new TestResult(name, "pass", watch.ElapsedMilliseconds, detail));
        Console.WriteLine("PASS " + name);
    }
    catch (Exception e)
    {
        results.Add(new TestResult(name, "fail", watch.ElapsedMilliseconds, e.ToString()));
        Console.WriteLine("FAIL " + name + " " + e.Message);
    }
}

static void Assert(bool condition, string message)
{
    if (!condition) throw new InvalidOperationException(message);
}

static void Throws<T>(Action work) where T : Exception
{
    try { work(); }
    catch (T) { return; }
    throw new InvalidOperationException($"Expected {typeof(T).Name}.");
}

internal sealed record TestResult(string Name, string Result, long DurationMs, object? Detail);
