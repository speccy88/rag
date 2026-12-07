using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.Data.Sqlite;
using static TechnicalKnowledgeBase.Storage.Schema;

namespace TechnicalKnowledgeBase.Storage;

public sealed partial class KnowledgeStore
{
    private const string DatabaseName = "knowledge.sqlite";
    private readonly object writeGate = new();
    private readonly StorageOptions configuration;
    private readonly DocumentExtraction extraction;
    private readonly string databasePath;
    private string? publishedPath;

    public KnowledgeStore(string directory, StorageOptions? configuration = null)
    {
        DirectoryPath = Path.GetFullPath(directory);
        if (DirectoryPath.StartsWith(@"\\", StringComparison.Ordinal))
            throw new ArgumentException("The owning database must be on a local volume.", nameof(directory));
        var root = Path.GetPathRoot(DirectoryPath);
        if (root is not null && new DriveInfo(root).DriveType == DriveType.Network)
            throw new ArgumentException("The owning database must be on a local volume.", nameof(directory));
        Directory.CreateDirectory(DirectoryPath);
        databasePath = Path.Combine(DirectoryPath, DatabaseName);
        this.configuration = configuration ?? new();
        extraction = new(this.configuration);
        using var db = Open(databasePath);
        Initialize(db);
        Execute(db, "PRAGMA journal_mode=WAL");
        LoadActiveSnapshot();
    }

    public string DirectoryPath { get; }
    public static IReadOnlyList<string> SupportedExtensions => DocumentExtraction.Extensions;
    public string IndexVersion
    {
        get
        {
            using var db = Open(databasePath);
            var local = Scalar(db, "SELECT value FROM configuration WHERE key='indexVersion'");
            return $"{local}:{Path.GetFileName(Volatile.Read(ref publishedPath))}";
        }
    }

    public ImportResult Import(string file, ImportOptions options, CancellationToken ct = default)
    {
        var original = Path.GetFullPath(file);
        var fileInfo = new FileInfo(original);
        var extension = fileInfo.Extension.ToLowerInvariant();
        if (!SupportedExtensions.Contains(extension)) throw new NotSupportedException($"Unsupported document format {extension}.");
        if (!fileInfo.Exists) throw new FileNotFoundException("Source file was not found.", original);
        if (fileInfo.Length > configuration.MaximumImportBytes) throw new InvalidDataException("Source file exceeds the configured size limit.");
        var sidecarPath = original + ".tkb.json";
        var sidecarText = File.Exists(sidecarPath) ? ReadSidecar(sidecarPath) : "{}";
        using var sidecar = JsonDocument.Parse(sidecarText, new JsonDocumentOptions { MaxDepth = 32 });
        var metadata = sidecar.RootElement;
        if (metadata.ValueKind != JsonValueKind.Object) throw new InvalidDataException("Document sidecar must be a JSON object.");
        var collection = Bound(options.Collection ?? ReadString(metadata, "collection") ?? "Documents", 100);
        var equipment = Bound(options.Equipment ?? ReadStringList(metadata, "equipment") ?? "", 500);
        var revision = Bound(options.Revision ?? ReadString(metadata, "revision") ?? "", 100);
        var date = NormalizeDate(options.Date ?? ReadString(metadata, "date") ?? fileInfo.LastWriteTimeUtc.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture));
        var title = Bound(options.Title ?? ReadString(metadata, "title") ?? Path.GetFileNameWithoutExtension(original), 300);
        var family = Bound(ReadString(metadata, "family") ?? "", 200);
        var relative = Bound(options.RelativeSource ?? ReadString(metadata, "relativeSource") ?? "", 1000);
        if (relative.Length > 0) ValidateRelative(relative);
        var explicitId = options.DocumentId ?? ReadString(metadata, "documentId");
        var language = options.Language ?? ReadString(metadata, "language");
        if (language is not null) language = NormalizeLanguage(language);
        var superseded = options.Superseded ?? ReadBool(metadata, "superseded");
        var fingerprint = extraction.ProcessingFingerprint(extension);
        var hash = HashFile(original, ct);
        string identity;
        string revisionId;
        string? observedHash;
        ExtractedDocument? cachedExtraction = null;
        lock (writeGate)
        {
            using var lookup = Open(databasePath);
            identity = ResolveIdentity(lookup, explicitId, original, collection, hash);
            revisionId = RevisionIdentifier(identity, revision);
            using var check = Command(lookup, """
                SELECT hash, fingerprint, collection, equipment, date, title, relative_source, sidecar, language, status, message,
                    (SELECT count(*) FROM anchors WHERE anchors.revision_id=revisions.id) AS count, superseded, managed_path, raw_extraction
                FROM revisions WHERE id=$revision
                """, null, ("$revision", revisionId));
            using var existing = check.ExecuteReader();
            var found = existing.Read();
            observedHash = found ? existing.GetString(0) : null;
            if (found && observedHash == hash && existing.GetString(1) == fingerprint &&
                (language is null || existing.GetString(8) == language) && (existing.GetString(9) is "indexed" or "ocr-indexed" or "partial"))
            {
                var raw = JsonSerializer.Deserialize<EvidencePart[]>(existing.GetString(14));
                if (raw is not null) cachedExtraction = new(raw, existing.GetString(9), existing.IsDBNull(10) ? null : existing.GetString(10));
            }
            if (found && observedHash == hash && existing.GetString(1) == fingerprint &&
                existing.GetString(2) == collection && existing.GetString(3) == equipment && existing.GetString(4) == date &&
                existing.GetString(5) == title && existing.GetString(6) == relative && existing.GetString(7) == sidecarText &&
                (language is null || existing.GetString(8) == language) && (superseded is null || existing.GetBoolean(12) == superseded) &&
                options.CopyOriginal == (existing.GetString(13).Length > 0) &&
                (!options.CopyOriginal || File.Exists(CombineRelative(DirectoryPath, existing.GetString(13)))) &&
                (existing.GetString(9) is "indexed" or "ocr-indexed" or "partial"))
            {
                var status = existing.GetString(9);
                var message = existing.IsDBNull(10) ? null : existing.GetString(10);
                var count = existing.GetInt32(11);
                existing.Close();
                if (Execute(lookup, "UPDATE revisions SET filename=$file, original_path=$path WHERE id=$id AND original_path<>$path",
                    null, ("$file", fileInfo.Name), ("$path", original), ("$id", revisionId)) > 0) BumpIndex(lookup, null);
                return new(identity, revisionId, fileInfo.Name, hash, status == "partial" ? "partial" : "unchanged", count, message);
            }
        }

        var managed = options.CopyOriginal ? $"objects/{hash}{extension}" : "";
        var readPath = original;
        if (options.CopyOriginal)
        {
            readPath = CombineRelative(DirectoryPath, managed);
            CopyObject(original, readPath, hash, ct);
        }
        ExtractedDocument extracted;
        try { extracted = cachedExtraction ?? extraction.Extract(readPath, language, ct); }
        catch (Exception e) when (e is not OperationCanceledException and not OutOfMemoryException)
        {
            extracted = new([], "failed", e.GetType().Name + ": " + e.Message);
        }
        if (!options.CopyOriginal && !string.Equals(hash, HashFile(original, ct), StringComparison.Ordinal))
            throw new IOException("Source changed during extraction. Import it again when writing has finished.");
        language ??= GuessLanguage(string.Join(' ', extracted.Parts.Take(50).Select(part => part.Text)));
        if (extracted.Parts.Count == 0 && extracted.Status == "indexed")
            extracted = extracted with { Status = "partial", Message = "The parser produced no searchable text." };
        var figures = ReadFigures(metadata);
        var facts = ReadFacts(metadata, equipment);

        lock (writeGate)
        {
            ct.ThrowIfCancellationRequested();
            using var db = Open(databasePath);
            using var tx = db.BeginTransaction();
            var currentHash = Scalar(db, "SELECT hash FROM revisions WHERE id=$id", tx, ("$id", revisionId)) as string;
            if (currentHash != observedHash && currentHash != hash)
                throw new IOException("A concurrent import changed this revision. Retry the current file.");
            var currentStatus = Scalar(db, "SELECT status FROM revisions WHERE id=$id", tx, ("$id", revisionId)) as string;
            if (extracted.Status == "failed" && currentStatus is "indexed" or "ocr-indexed")
                return new(identity, revisionId, fileInfo.Name, hash, "failed", 0, "Previous indexed revision retained. " + extracted.Message);

            Execute(db, "INSERT INTO documents(id,family,kind) VALUES($id,$family,$kind) ON CONFLICT(id) DO UPDATE SET family=excluded.family,kind=excluded.kind",
                tx, ("$id", identity), ("$family", family), ("$kind", extension[1..]));
            Execute(db, "DELETE FROM tombstones WHERE id=$id", tx, ("$id", identity));
            Execute(db, "DELETE FROM revisions WHERE id=$id", tx, ("$id", revisionId));
            if (superseded != true && revision.Length > 0 && extracted.Status is not "failed")
            {
                Execute(db, """
                    UPDATE revisions SET superseded=1
                    WHERE document_id=$doc AND date<=$date AND id<>$id;
                    DELETE FROM vectors WHERE anchor_id IN (
                        SELECT anchors.id FROM anchors JOIN revisions ON revisions.id=anchors.revision_id
                        WHERE revisions.document_id=$doc AND revisions.superseded=1);
                    DELETE FROM summaries WHERE revision_id IN (SELECT id FROM revisions WHERE document_id=$doc AND superseded=1);
                    """, tx, ("$doc", identity), ("$date", date), ("$id", revisionId));
                if (superseded is null && Scalar(db, "SELECT 1 FROM revisions WHERE document_id=$doc AND superseded=0 AND date>$date LIMIT 1",
                    tx, ("$doc", identity), ("$date", date)) is not null) superseded = true;
            }

            var revisionRecord = new RevisionData(revisionId, identity, fileInfo.Name, original, managed, relative, hash,
                fingerprint, title, collection, language, revision, equipment, date, extracted.Status,
                extracted.Message, superseded == true, JsonSerializer.Serialize(extracted.Parts), sidecarText);
            InsertRevision(db, tx, revisionRecord);
            var parts = extracted.Status == "failed" ? [] : extracted.Parts;
            var identifiers = IndexEvidence(db, tx, revisionRecord, parts, figures, ct);
            IndexFacts(db, tx, revisionRecord, facts, identifiers);
            BumpIndex(db, tx);
            tx.Commit();
            return new(identity, revisionId, fileInfo.Name, hash, extracted.Status, identifiers.Count, extracted.Message);
        }
    }

    public bool DeleteDocument(string documentId)
    {
        if (string.IsNullOrWhiteSpace(documentId) || documentId.StartsWith("note-", StringComparison.Ordinal)) return false;
        lock (writeGate)
        {
            using var db = Open(databasePath);
            var exists = Scalar(db, "SELECT 1 FROM documents WHERE id=$id", null, ("$id", documentId)) is not null;
            if (!exists)
            {
                var active = Volatile.Read(ref publishedPath);
                if (active is null) return false;
                using var published = OpenPublished(active);
                exists = Scalar(published, "SELECT 1 FROM documents d WHERE d.id=$id AND " + OverlayClause,
                    null, ("$id", documentId)) is not null;
                if (!exists) return false;
            }
            using var tx = db.BeginTransaction();
            Execute(db, "DELETE FROM documents WHERE id=$id", tx, ("$id", documentId));
            Tombstone(db, tx, documentId);
            BumpIndex(db, tx);
            tx.Commit();
            return true;
        }
    }

    private static void InsertRevision(SqliteConnection db, SqliteTransaction tx, RevisionData revision)
    {
        Execute(db, """
            INSERT INTO revisions(id,document_id,filename,original_path,managed_path,relative_source,hash,fingerprint,title,
                collection,language,revision,equipment,date,imported_at,status,message,superseded,raw_extraction,sidecar)
            VALUES($id,$document,$filename,$path,$managed,$relative,$hash,$fingerprint,$title,
                $collection,$language,$revision,$equipment,$date,$now,$status,$message,$superseded,$raw,$sidecar)
            """, tx, ("$id", revision.Id), ("$document", revision.DocumentId), ("$filename", revision.Filename),
            ("$path", revision.OriginalPath), ("$managed", revision.ManagedPath), ("$relative", revision.RelativeSource),
            ("$hash", revision.Hash), ("$fingerprint", revision.Fingerprint), ("$title", revision.Title),
            ("$collection", revision.Collection), ("$language", revision.Language), ("$revision", revision.Revision),
            ("$equipment", revision.Equipment), ("$date", revision.Date), ("$now", Now()), ("$status", revision.Status),
            ("$message", revision.Message), ("$superseded", revision.Superseded), ("$raw", revision.Raw), ("$sidecar", revision.Sidecar));

        foreach (var identifier in SplitIdentifiers(revision.Equipment))
            Execute(db, "INSERT OR IGNORE INTO equipment VALUES($revision,$value,$key)", tx,
                ("$revision", revision.Id), ("$value", identifier), ("$key", IdentifierKey(identifier)));
    }

    private static List<(string Id, EvidencePart Part)> IndexEvidence(SqliteConnection db, SqliteTransaction tx,
        RevisionData revision, IReadOnlyList<EvidencePart> original, List<(int? Page, string? Section, string Title, string Json)> figures,
        CancellationToken ct)
    {
        var parts = original.ToList();
        foreach (var figure in figures)
            if (!parts.Any(part => LocatorMatches(part, figure.Page, figure.Section, null)))
                parts.Add(new(figure.Title, figure.Section ?? (figure.Page is { } page ? $"Page {page}" : "Figure"), figure.Page));
        if (parts.Count == 0 && revision.Status != "failed") parts.Add(new("", "Original source"));
        var result = new List<(string Id, EvidencePart Part)>();
        var used = new HashSet<string>(StringComparer.Ordinal);
        foreach (var part in parts)
        {
            ct.ThrowIfCancellationRequested();
            var sectionId = "s-" + StableHash($"{revision.Id}\n{part.Page}\n{part.Section}");
            var locator = $"{revision.Id}\n{part.Page}\n{part.Section}\n{part.Cell}\n{part.Offset}";
            var id = "a-" + StableHash(locator);
            for (var collision = 1; !used.Add(id); collision++) id = "a-" + StableHash(locator + "\n" + collision);
            var figure = figures.FirstOrDefault(figure => LocatorMatches(part, figure.Page, figure.Section, null));
            Execute(db, """
                INSERT OR IGNORE INTO sections(id,revision_id,page,path) VALUES($section_id,$rev,$page,$section);
                INSERT INTO anchors(id,revision_id,section_id,page,printed_page,section,cell,offset,raw_text,bounds,figure)
                    VALUES($anchor,$rev,$section_id,$page,$printed_page,$section,$cell,$offset,$raw,$bounds,$figure);
                INSERT INTO chunks(anchor_id,title,body,equipment,section) VALUES($anchor,$title,$body,$equipment,$section);
                """, tx, ("$section_id", sectionId), ("$rev", revision.Id), ("$page", part.Page), ("$anchor", id),
                ("$section", part.Section), ("$printed_page", part.PrintedPage), ("$cell", part.Cell), ("$offset", part.Offset),
                ("$raw", part.Text), ("$bounds", part.Bounds), ("$figure", figure.Json), ("$title", revision.Title),
                ("$body", SearchText(part.Text + (figure.Title is null ? "" : "\n" + figure.Title))), ("$equipment", revision.Equipment));
            result.Add((id, part));
        }
        return result;
    }

    private static void IndexFacts(SqliteConnection db, SqliteTransaction tx, RevisionData revision,
        List<SidecarFact> facts, List<(string Id, EvidencePart Part)> parts)
    {
        for (var index = 0; index < facts.Count; index++)
        {
            var fact = facts[index];
            var eligible = parts.Where(item => LocatorMatches(item.Part, fact.Page, fact.Section, fact.Cell)).ToArray();
            if (eligible.Length == 0 && fact.Cell is null && fact.Page is not null)
                eligible = parts.Where(item => item.Part.Page == fact.Page && item.Part.Text.Contains(fact.Value, StringComparison.OrdinalIgnoreCase)).ToArray();
            if (eligible.Length == 0) continue;
            var anchor = eligible.FirstOrDefault(item => item.Part.Text.Contains(fact.Value, StringComparison.OrdinalIgnoreCase));
            if (anchor == default) anchor = eligible[0];
            Execute(db, "INSERT INTO facts VALUES($id,$anchor,$key,$value,$unit,$conditions,$equipment,$verification,$aliases,$cell,$page,$section)", tx,
                ("$id", "f-" + StableHash(revision.Id + "\n" + index)), ("$anchor", anchor.Id), ("$key", fact.Key),
                ("$value", fact.Value), ("$unit", fact.Unit), ("$conditions", fact.Conditions), ("$equipment", fact.Equipment),
                ("$verification", fact.Verification), ("$aliases", JsonSerializer.Serialize(fact.Aliases)),
                ("$cell", fact.Cell), ("$page", fact.Page), ("$section", fact.Section));
            foreach (var identifier in SplitIdentifiers(fact.Equipment))
                Execute(db, "INSERT OR IGNORE INTO equipment VALUES($revision,$value,$key)", tx,
                    ("$revision", revision.Id), ("$value", identifier), ("$key", IdentifierKey(identifier)));
        }
    }

    private static bool LocatorMatches(EvidencePart part, int? page, string? section, string? cell)
    {
        if (page is not null && part.Page != page) return false;
        if (cell is not null)
        {
            if (part.Cell is null) return false;
            if (!cell.Contains('!', StringComparison.Ordinal) && part.Cell.StartsWith("CSV!", StringComparison.Ordinal)) cell = "CSV!" + cell;
            if (part.Cell.Equals(cell, StringComparison.OrdinalIgnoreCase)) return true;
            var expected = cell.Split('!', 2);
            var span = part.Cell.Split('!', 2);
            if (expected.Length != 2 || span.Length != 2 || !expected[0].Equals(span[0], StringComparison.OrdinalIgnoreCase)) return false;
            var coordinate = CellReference().Match(expected[1]);
            var start = CellReference().Match(span[1].Split(':')[0]);
            var end = CellReference().Match(span[1].Split(':')[^1]);
            return coordinate.Success && start.Success && end.Success && coordinate.Groups[2].Value == start.Groups[2].Value &&
                start.Groups[2].Value == end.Groups[2].Value && ColumnIndex(coordinate) >= ColumnIndex(start) && ColumnIndex(coordinate) <= ColumnIndex(end);
        }
        return section is null || part.Section.Contains(section, StringComparison.OrdinalIgnoreCase) ||
            page is not null && part.Text.Contains(section, StringComparison.OrdinalIgnoreCase);
    }

    private static int ColumnIndex(Match cell)
    {
        var result = 0;
        foreach (var ch in cell.Groups[1].Value.ToUpperInvariant()) result = result * 26 + ch - 'A' + 1;
        return result;
    }

    private static string ResolveIdentity(SqliteConnection db, string? explicitId, string filename, string collection, string hash)
    {
        if (!string.IsNullOrWhiteSpace(explicitId)) return "d-" + StableHash(collection + "\n" + explicitId.Trim());
        var original = Scalar(db, "SELECT document_id FROM revisions WHERE original_path=$path COLLATE NOCASE AND collection=$coll ORDER BY imported_at DESC LIMIT 1",
            null, ("$path", filename), ("$coll", collection)) as string;
        if (original is not null) return original;
        var oldPath = "";
        string? identity = null;
        using (var matches = Command(db, "SELECT document_id,original_path FROM revisions WHERE hash=$hash AND collection=$coll ORDER BY imported_at DESC LIMIT 2",
            null, ("$hash", hash), ("$coll", collection)))
        using (var rows = matches.ExecuteReader())
            if (rows.Read())
            {
                identity = rows.GetString(0);
                oldPath = rows.GetString(1);
                if (rows.Read() && rows.GetString(0) != identity) identity = null;
            }
        return identity is not null && !File.Exists(oldPath) ? identity : "d-" + StableHash(collection + "\n" + filename.ToUpperInvariant());
    }

    private static List<SidecarFact> ReadFacts(JsonElement metadata, string fallbackEquipment)
    {
        if (!metadata.TryGetProperty("facts", out var value) || value.ValueKind != JsonValueKind.Array) return [];
        var results = new List<SidecarFact>();
        foreach (var fact in value.EnumerateArray().Take(10_000))
        {
            if (fact.ValueKind != JsonValueKind.Object) continue;
            var key = ReadString(fact, "key");
            var quantity = ReadString(fact, "value");
            if (string.IsNullOrWhiteSpace(key) || string.IsNullOrWhiteSpace(quantity)) continue;
            results.Add(new(Bound(key, 200), Bound(quantity, 500), Bound(ReadString(fact, "unit") ?? "", 100),
                Bound(ReadString(fact, "conditions") ?? "", 1000), Bound(ReadString(fact, "equipment") ?? fallbackEquipment, 500),
                Bound(ReadString(fact, "verification") ?? "unverified", 100),
                ReadInt(fact, "page"), ReadString(fact, "section"), ReadString(fact, "cell"),
                (ReadStringList(fact, "aliases") ?? "").Split('|', StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries)));
        }
        return results;
    }

    private static List<(int? Page, string? Section, string Title, string Json)> ReadFigures(JsonElement metadata)
    {
        if (!metadata.TryGetProperty("figures", out var value) || value.ValueKind != JsonValueKind.Array) return [];
        return value.EnumerateArray().Take(1000).Where(figure => figure.ValueKind == JsonValueKind.Object)
            .Select(figure => (ReadInt(figure, "page"), ReadString(figure, "section"), ReadString(figure, "title") ?? "Figure", figure.GetRawText())).ToList();
    }

    private static string? ReadString(JsonElement obj, string key) => obj.TryGetProperty(key, out var value) ? value.ValueKind switch
    {
        JsonValueKind.String => value.GetString(), JsonValueKind.Number => value.GetRawText(), _ => null
    } : null;

    private static string? ReadStringList(JsonElement obj, string key) => obj.TryGetProperty(key, out var value) && value.ValueKind == JsonValueKind.Array
        ? string.Join(" | ", value.EnumerateArray().Where(item => item.ValueKind == JsonValueKind.String).Select(item => item.GetString())) : ReadString(obj, key);
    private static int? ReadInt(JsonElement obj, string key) => obj.TryGetProperty(key, out var value) && value.ValueKind == JsonValueKind.Number && value.TryGetInt32(out var result) ? result : null;
    private static bool? ReadBool(JsonElement obj, string key) => obj.TryGetProperty(key, out var value) && value.ValueKind is JsonValueKind.True or JsonValueKind.False ? value.GetBoolean() : null;

    private static string ReadSidecar(string file)
    {
        if (new FileInfo(file).Length > 4 * 1024 * 1024) throw new InvalidDataException("Sidecar exceeds 4 MiB.");
        return DocumentExtraction.ReadText(file);
    }

    private static string NormalizeLanguage(string language) => language.Trim().ToLowerInvariant() switch
    {
        "en" or "eng" or "en-us" or "en-ca" or "en-gb" => "en",
        "fr" or "fra" or "fr-ca" or "fr-fr" => "fr",
        "mixed" or "bi" or "bilingual" or "en+fr" or "fr+en" => "mixed",
        _ => "und"
    };

    private static string GuessLanguage(string text)
    {
        var tokens = SearchTokens().Matches(text.ToLowerInvariant()).Select(token => token.Value).ToArray();
        var french = tokens.Count(token => token is "avec" or "pour" or "dans" or "les" or "des" or "une" or "est" or "pas" or "du" or "aux" or "sur");
        var english = tokens.Count(token => token is "the" or "for" or "with" or "and" or "of" or "from" or "are" or "in" or "at" or "not");
        if (french == 0 && english == 0) return "und";
        if (french >= 8 && english >= 8 && Math.Max(french, english) <= 2 * Math.Min(french, english)) return "mixed";
        return french > english ? "fr" : "en";
    }

    private static string NormalizeDate(string value) => DateOnly.TryParseExact(value, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var date)
        ? date.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture) : throw new ArgumentException("Date must use YYYY-MM-DD.");
    private static string Bound(string value, int length) => value.Length <= length ? value : throw new ArgumentException($"Value exceeds {length} characters.");
    private static string RevisionIdentifier(string documentId, string revision) => "r-" + StableHash(documentId + "\n" + revision);
    private static string Now() => DateTime.UtcNow.ToString("O", CultureInfo.InvariantCulture);
    private static string StableHash(string value) => Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(value)));
    private static string HashFile(string path, CancellationToken ct = default)
    {
        using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
        return Convert.ToHexStringLower(SHA256.HashDataAsync(stream, ct).AsTask().GetAwaiter().GetResult());
    }

    private static void CopyObject(string source, string destination, string expected, CancellationToken ct)
    {
        if (File.Exists(destination) && HashFile(destination, ct) == expected) return;
        Directory.CreateDirectory(Path.GetDirectoryName(destination)!);
        var temp = destination + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            using (var input = new FileStream(source, FileMode.Open, FileAccess.Read, FileShare.Read))
            using (var output = new FileStream(temp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                input.CopyToAsync(output, ct).GetAwaiter().GetResult();
                output.Flush(true);
            }
            if (HashFile(temp, ct) != expected) throw new IOException("Source hash changed or the publication contained a corrupt object.");
            File.Move(temp, destination, overwrite: true);
        }
        finally { File.Delete(temp); }
    }

    private static SqliteConnection Open(string path, bool readOnly = false)
    {
        var sqlitePath = NativePath(path);
        var cs = new SqliteConnectionStringBuilder
        {
            DataSource = sqlitePath, Mode = readOnly ? SqliteOpenMode.ReadOnly : SqliteOpenMode.ReadWriteCreate,
            ForeignKeys = true, Pooling = false, DefaultTimeout = 8,
            Vfs = OperatingSystem.IsWindows() ? "win32-longpath" : null
        };
        var db = new SqliteConnection(cs.ToString());
        try { db.Open(); return db; }
        catch { db.Dispose(); throw; }
    }

    private static string NativePath(string path)
    {
        if (!OperatingSystem.IsWindows() || path.Length < 240 || path.StartsWith(@"\\?\", StringComparison.Ordinal)) return path;
        return path.StartsWith(@"\\", StringComparison.Ordinal) ? @"\\?\UNC\" + path[2..] : @"\\?\" + path;
    }

    private static void BumpIndex(SqliteConnection db, SqliteTransaction? tx) =>
        Execute(db, "UPDATE configuration SET value=$value WHERE key='indexVersion'", tx, ("$value", Guid.NewGuid().ToString("N")));
    private static void Tombstone(SqliteConnection db, SqliteTransaction tx, string id) =>
        Execute(db, "INSERT INTO tombstones VALUES($id,$now) ON CONFLICT(id) DO UPDATE SET deleted_at=excluded.deleted_at",
            tx, ("$id", id), ("$now", Now()));

    private static string IdentifierKey(string value) => value.Normalize(NormalizationForm.FormKC).ToUpperInvariant();
    private static IEnumerable<string> SplitIdentifiers(string text) => text.Split([',', ';', '|', ' '], StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries);
    private static string SearchText(string value) => value.Normalize(NormalizationForm.FormC).Replace('\u00a0', ' ').Replace('\u202f', ' ');

    private sealed record RevisionData(string Id, string DocumentId, string Filename, string OriginalPath, string ManagedPath,
        string RelativeSource, string Hash, string Fingerprint, string Title, string Collection, string Language, string Revision,
        string Equipment, string Date, string Status, string? Message, bool Superseded, string Raw, string Sidecar);
    private sealed record SidecarFact(string Key, string Value, string Unit, string Conditions, string Equipment,
        string Verification, int? Page, string? Section, string? Cell, string[] Aliases);

    [GeneratedRegex(@"^([A-Za-z]{1,4})([1-9]\d{0,7})$")]
    private static partial Regex CellReference();

    [GeneratedRegex(@"[\p{L}\p{M}\p{N}]+(?:[-’'][\p{L}\p{M}\p{N}]+)*", RegexOptions.CultureInvariant)]
    private static partial Regex SearchTokens();
}
