using System.Buffers.Binary;
using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.Data.Sqlite;
using static TechnicalKnowledgeBase.Storage.Schema;

namespace TechnicalKnowledgeBase.Storage;

public sealed partial class KnowledgeStore
{
    private const string OverlayClause = "NOT EXISTS (SELECT 1 FROM overlay.documents od WHERE od.id=d.id) AND NOT EXISTS (SELECT 1 FROM overlay.tombstones ot WHERE ot.id=d.id)";
    private const string HitFields = """
        a.id,d.id,r.id,r.title,a.raw_text,r.language,r.revision,a.page,a.printed_page,
        a.section,a.cell,r.collection,r.equipment,d.kind,r.date,r.superseded
        """;
    private const string HitTables = "anchors a JOIN revisions r ON r.id=a.revision_id JOIN documents d ON d.id=r.document_id";
    private const string TermStopWordList = " a an and are at be by can do does for from how in is it of on or should the to was were what when where which who will with would you le la les un une des du de ce ces cet cette en est et il ils elle elles je me ma mon mes ne pas ou où par pour que quel quelle quelles quels qui quoi se sa ses son sur tu sont doit selon peut au aux combien comment dans dont avoir être plus sous avec ";

    public IReadOnlyList<SearchHit> Search(string query, SearchOptions options, CancellationToken ct = default)
    {
        var limit = Math.Clamp(options.Limit, 1, 200);
        var profile = ParseTerms(query);
        if (query.Length > 0 && profile.Terms.Length == 0) return [];
        var hits = new List<SearchHit>();
        ForEachDatabase((db, snapshot) =>
        {
            ct.ThrowIfCancellationRequested();
            var filters = Filter(options, snapshot);
            filters.Parameters.Add(("$limit", limit));
            var exact = "0";
            if (profile.Identifiers.Length > 0)
            {
                var exactKeys = InClause(profile.Identifiers.Select(IdentifierKey), "$exact", filters.Parameters);
                exact = $"CASE WHEN EXISTS (SELECT 1 FROM equipment e WHERE e.revision_id=r.id AND e.search_key IN ({exactKeys})) THEN -15 ELSE 0 END";
            }
            using var cmd = profile.Terms.Length == 0
                ? Command(db, $"SELECT {HitFields}, substr(a.raw_text,1,440), 0.0 FROM {HitTables} WHERE {filters.Where} ORDER BY r.date DESC, a.offset, a.id LIMIT $limit",
                        null, filters.Parameters.ToArray())
                : KeywordCommand(db, profile.Terms, filters, exact);
            using var reader = cmd.ExecuteReader();
            while (reader.Read())
            {
                ct.ThrowIfCancellationRequested();
                hits.Add(ReadHit(reader, reader.GetString(16), reader.GetDouble(17)));
            }
        });
        return hits.OrderBy(hit => hit.Score).ThenByDescending(hit => hit.Date).ThenBy(hit => hit.AnchorId, StringComparer.Ordinal).Take(limit).ToArray();
    }

    private static SqliteCommand KeywordCommand(SqliteConnection db, string[] terms, QueryFilter filters, string exact)
    {
        var clauses = terms.Select(term => '"' + term.Replace("\"", "\"\"", StringComparison.Ordinal) + '"');
        filters.Parameters.Add(("$match", string.Join(" OR ", clauses)));
        return Command(db, $"""
            SELECT {HitFields}, snippet(chunks_fts,1,'⟦','⟧',' … ',44), bm25(chunks_fts,4,1,9,3)+{exact} AS score
            FROM chunks_fts JOIN chunks c ON c.id=chunks_fts.rowid JOIN anchors a ON a.id=c.anchor_id
            JOIN revisions r ON r.id=a.revision_id JOIN documents d ON d.id=r.document_id
            WHERE chunks_fts MATCH $match AND {filters.Where}
            ORDER BY score, r.date DESC, a.id LIMIT $limit
            """, null, filters.Parameters.ToArray());
    }

    public IReadOnlyList<SemanticCandidate> GetSemanticCandidates(SearchOptions options, CancellationToken ct = default)
    {
        var candidates = new List<SemanticCandidate>();
        ForEachDatabase((db, snapshot) =>
        {
            var filter = Filter(options, snapshot);
            using var cmd = Command(db, $"SELECT {HitFields} FROM {HitTables} WHERE {filter.Where} ORDER BY a.id",
                null, filter.Parameters.ToArray());
            using var rows = cmd.ExecuteReader();
            while (rows.Read())
            {
                ct.ThrowIfCancellationRequested();
                var text = rows.GetString(4);
                if (string.IsNullOrWhiteSpace(text)) continue;
                var hit = ReadHit(rows, ShortExcerpt(text), 0);
                candidates.Add(new(hit, string.Join('\n', new[] { hit.Title, hit.Equipment, hit.Section, hit.Text }.Where(value => !string.IsNullOrWhiteSpace(value))),
                    snapshot is null && !hit.Superseded));
            }
        });
        return candidates;
    }

    public IReadOnlyList<StoredVector> GetVectors(SearchOptions options, string fingerprint, CancellationToken ct = default)
    {
        var vectors = new List<StoredVector>();
        ForEachDatabase((db, snapshot) =>
        {
            var filter = Filter(options, snapshot);
            filter.Parameters.Add(("$fingerprint", fingerprint));
            using var cmd = Command(db, $"""
                SELECT {HitFields}, v.values_blob, v.ordinal, p.dimension
                FROM {HitTables} JOIN vectors v ON v.anchor_id=a.id JOIN vector_profiles p ON p.fingerprint=v.fingerprint
                WHERE v.fingerprint=$fingerprint AND {filter.Where} ORDER BY a.id, v.ordinal
                """, null, filter.Parameters.ToArray());
            using var rows = cmd.ExecuteReader();
            while (rows.Read())
            {
                ct.ThrowIfCancellationRequested();
                var bytes = (byte[])rows.GetValue(16);
                var dimension = rows.GetInt32(18);
                if (dimension is < 1 or > 8192 || bytes.Length != dimension * sizeof(float))
                    throw new InvalidDataException($"Vector {rows.GetString(0)} has an incompatible dimension.");
                var values = new float[dimension];
                for (var index = 0; index < values.Length; index++)
                    values[index] = BinaryPrimitives.ReadSingleLittleEndian(bytes.AsSpan(index * sizeof(float), sizeof(float)));
                if (values.Any(value => !float.IsFinite(value))) throw new InvalidDataException("Vector contains nonfinite components.");
                vectors.Add(new(ReadHit(rows, ShortExcerpt(rows.GetString(4)), 0), values, rows.GetInt32(17)));
            }
        });
        return vectors;
    }

    public void SaveVector(string anchorId, string fingerprint, float[] values) => SaveVectorBatch(anchorId, fingerprint, [values]);

    public void SaveVectorBatch(string anchorId, string fingerprint, IReadOnlyList<float[]> values, string? expectedText = null)
    {
        if (string.IsNullOrWhiteSpace(fingerprint) || fingerprint.Length > 2048) throw new ArgumentException("A complete fingerprint is required.", nameof(fingerprint));
        if (values.Count == 0 || values.Count > 1024) throw new ArgumentException("At least one and no more than 1024 windows are required.", nameof(values));
        var dimension = values[0].Length;
        if (dimension is < 1 or > 8192 || values.Any(row => row.Length != dimension || row.Any(value => !float.IsFinite(value))))
            throw new ArgumentException("Vectors must have matching supported dimensions and finite values.", nameof(values));
        lock (writeGate)
        {
            using var db = Open(databasePath);
            using var tx = db.BeginTransaction();
            using (var anchor = Command(db, """
                SELECT r.title,r.equipment,a.section,a.raw_text FROM anchors a JOIN revisions r ON r.id=a.revision_id WHERE a.id=$anchor AND r.superseded=0
                """, tx, ("$anchor", anchorId)))
            using (var reader = anchor.ExecuteReader())
            {
                if (!reader.Read()) return;
                var actualText = string.Join('\n', Enumerable.Range(0, 4).Select(reader.GetString).Where(value => !string.IsNullOrWhiteSpace(value)));
                if (expectedText is not null && !expectedText.Equals(actualText, StringComparison.Ordinal)) return;
            }
            Execute(db, "INSERT OR IGNORE INTO vector_profiles VALUES($fingerprint,$dimension)", tx,
                ("$fingerprint", fingerprint), ("$dimension", dimension));
            var expected = Convert.ToInt32(Scalar(db, "SELECT dimension FROM vector_profiles WHERE fingerprint=$fingerprint", tx,
                ("$fingerprint", fingerprint)), CultureInfo.InvariantCulture);
            if (expected != dimension) throw new InvalidDataException($"Profile requires dimension {expected}. Received {dimension}.");
            Execute(db, "DELETE FROM vectors WHERE anchor_id=$anchor AND fingerprint=$fingerprint", tx, ("$anchor", anchorId), ("$fingerprint", fingerprint));
            for (var row = 0; row < values.Count; row++)
            {
                var blob = new byte[dimension * sizeof(float)];
                for (var index = 0; index < dimension; index++)
                    BinaryPrimitives.WriteSingleLittleEndian(blob.AsSpan(index * sizeof(float), sizeof(float)), values[row][index]);
                Execute(db, "INSERT INTO vectors VALUES($anchor,$fingerprint,$ordinal,$blob)", tx,
                    ("$anchor", anchorId), ("$fingerprint", fingerprint), ("$ordinal", row), ("$blob", blob));
            }
            tx.Commit();
        }
    }

    public IReadOnlyList<FactResult> LookupFacts(string query, SearchOptions options)
    {
        var parsed = ParseTerms(query);
        if (parsed.Terms.Length == 0) return [];
        var queryKey = PhraseKey(query);
        var possibleIds = parsed.Identifiers.Select(IdentifierKey).ToHashSet(StringComparer.Ordinal);
        var results = new List<(FactResult Fact, int Rank)>();
        ForEachDatabase((db, snapshot) =>
        {
            var filter = Filter(options, snapshot);
            var exact = "1";
            if (parsed.Identifiers.Length > 0)
            {
                var exactKeys = InClause(parsed.Identifiers.Select(IdentifierKey), "$factexact", filter.Parameters);
                exact = $"EXISTS (SELECT 1 FROM equipment e WHERE e.revision_id=r.id AND e.search_key IN ({exactKeys}))";
            }
            using var cmd = Command(db, $"""
                SELECT f.id,f.key,f.value,f.unit,f.conditions,f.verification,f.equipment,f.anchor_id,r.revision,r.id,r.collection,r.superseded,f.aliases,
                    f.cell,f.page,f.section,r.language
                FROM {HitTables} JOIN facts f ON f.anchor_id=a.id
                WHERE {filter.Where} AND {exact} ORDER BY r.superseded, r.date DESC, f.id LIMIT 5000
                """, null, filter.Parameters.ToArray());
            using var rows = cmd.ExecuteReader();
            while (rows.Read())
            {
                if (possibleIds.Count > 0 && !SplitIdentifiers(rows.GetString(6)).Select(IdentifierKey).Any(possibleIds.Contains)) continue;
                var aliases = JsonSerializer.Deserialize<string[]>(rows.GetString(12)) ?? [];
                var names = aliases.Prepend(rows.GetString(1)).Select(value => PhraseKey(value).Trim()).Where(value => value.Length > 1).ToArray();
                var rank = names.Select(value => queryKey.Contains(' ' + value + ' ', StringComparison.Ordinal) ? value.Length : 0).DefaultIfEmpty().Max();
                if (rank == 0) continue;
                var result = new FactResult(rows.GetString(0), rows.GetString(1), rows.GetString(2), rows.GetString(3), rows.GetString(4),
                    rows.GetString(5), rows.GetString(6), rows.GetString(7), rows.GetString(8), rows.GetString(9), rows.GetString(10), rows.GetBoolean(11), aliases,
                    String(rows, 13), Number(rows, 14), String(rows, 15), rows.GetString(16));
                results.Add((result, rank));
            }
        });
        return results.OrderByDescending(result => result.Rank).ThenBy(result => result.Fact.Superseded).ThenBy(result => result.Fact.Id, StringComparer.Ordinal)
            .Select(result => result.Fact).Take(Math.Clamp(options.Limit, 1, 100)).ToArray();
    }

    public SourceAnchor? GetSource(string anchorId, IReadOnlyList<string>? allowedCollections = null)
    {
        SourceAnchor? result = null;
        ForEachDatabase((db, snapshot) =>
        {
            if (result is not null) return;
            var filter = Filter(new SearchOptions(IncludeSuperseded: true, AllowedCollections: allowedCollections), snapshot);
            filter.Parameters.Add(("$anchor", anchorId));
            using var cmd = Command(db, $"""
                SELECT a.id,d.id,r.id,r.filename,r.title,a.raw_text,r.language,r.revision,a.page,a.printed_page,a.section,a.cell,
                    r.collection,d.kind,r.status,a.offset,a.bounds,r.superseded,a.figure,r.original_path,r.managed_path,r.relative_source,r.hash
                FROM {HitTables} WHERE a.id=$anchor AND {filter.Where}
                """, null, filter.Parameters.ToArray());
            using var row = cmd.ExecuteReader();
            if (!row.Read()) return;
            var collection = row.GetString(12);
            var hash = row.GetString(22);
            var location = SourcePath(snapshot, collection, row.GetString(19), row.GetString(20), row.GetString(21), hash);
            result = new(row.GetString(0), row.GetString(1), row.GetString(2), row.GetString(3), location, hash, row.GetString(4), row.GetString(5),
                row.GetString(6), row.GetString(7), Number(row, 8), String(row, 9), row.GetString(10), String(row, 11), collection,
                row.GetString(13), row.GetString(14), row.GetInt32(15), String(row, 16), row.GetBoolean(17), String(row, 18));
        });
        return result;
    }

    public byte[]? RenderPreview(string anchorId, IReadOnlyList<string>? allowedCollections = null)
    {
        var source = GetSource(anchorId, allowedCollections);
        if (source is null || source.Path.Length == 0) return null;
        if (source.DocumentType == "pdf") return DocumentExtraction.RenderPdf(source.Path, source.Page ?? 1, source.BoundsJson);
        return source.DocumentType is "png" or "jpg" or "jpeg" or "bmp" or "gif" or "webp" or "tif" or "tiff"
            ? DocumentExtraction.RenderImage(source.Path, source.BoundsJson) : null;
    }

    public IReadOnlyList<string> ListCollections(IReadOnlyList<string>? allowedCollections = null)
    {
        var result = new HashSet<string>(StringComparer.Ordinal);
        ForEachDatabase((db, snapshot) =>
        {
            var filter = Filter(new SearchOptions(IncludeSuperseded: true, AllowedCollections: allowedCollections), snapshot);
            using var cmd = Command(db, $"SELECT DISTINCT r.collection FROM revisions r JOIN documents d ON d.id=r.document_id WHERE {filter.Where}", null, filter.Parameters.ToArray());
            using var rows = cmd.ExecuteReader();
            while (rows.Read()) result.Add(rows.GetString(0));
        });
        return result.Order(StringComparer.OrdinalIgnoreCase).ToArray();
    }

    public string? GetSummary(string revisionId, string profile, IReadOnlyList<string>? allowedCollections = null)
    {
        string? result = null;
        ForEachDatabase((db, snapshot) =>
        {
            if (result is not null) return;
            var filter = Filter(new SearchOptions(AllowedCollections: allowedCollections), snapshot);
            filter.Parameters.Add(("$revision", revisionId));
            filter.Parameters.Add(("$profile", profile));
            result = Scalar(db, $"""
                SELECT s.content FROM summaries s JOIN revisions r ON r.id=s.revision_id JOIN documents d ON d.id=r.document_id
                WHERE r.id=$revision AND s.config=$profile AND {filter.Where}
                """, null, filter.Parameters.ToArray()) as string;
        });
        return result;
    }

    public void SaveSummary(string revisionId, string profile, string text)
    {
        lock (writeGate)
        {
            using var db = Open(databasePath);
            Execute(db, """
                INSERT INTO summaries(revision_id,config,content) SELECT r.id,$config,$text FROM revisions r
                WHERE r.id=$revision AND r.superseded=0
                ON CONFLICT(revision_id,config) DO UPDATE SET content=excluded.content
                """, null, ("$revision", revisionId), ("$config", profile), ("$text", text));
        }
    }

    private void ForEachDatabase(Action<SqliteConnection, string?> work)
    {
        var active = Volatile.Read(ref publishedPath);
        using (var local = Open(databasePath)) work(local, null);
        if (active is null) return;
        using var snapshot = OpenPublished(active);
        work(snapshot, active);
    }

    private SqliteConnection OpenPublished(string snapshot)
    {
        var db = Open(Path.Combine(snapshot, DatabaseName), readOnly: true);
        try
        {
            Execute(db, "ATTACH DATABASE $local AS overlay", null, ("$local", NativePath(databasePath)));
            return db;
        }
        catch { db.Dispose(); throw; }
    }

    private string SourcePath(string? snapshot, string collection, string original, string managed, string relative, string hash)
    {
        if (managed.Length > 0)
        {
            var path = CombineRelative(snapshot ?? DirectoryPath, managed);
            if (File.Exists(path)) return path;
        }
        if (relative.Length > 0 && configuration.SourceRoots?.TryGetValue(collection, out var root) == true)
        {
            var path = CombineRelative(root, relative);
            if (MatchesHash(path, hash)) return path;
        }
        return snapshot is null && original.Length > 0 && MatchesHash(original, hash) ? original : "";
    }

    private static bool MatchesHash(string path, string hash)
    {
        try { return File.Exists(path) && HashFile(path) == hash; }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { return false; }
    }

    private static QueryFilter Filter(SearchOptions options, string? snapshot)
    {
        List<string> terms = ["r.status <> 'failed'"];
        List<(string Name, object? Value)> parameters = [];
        if (snapshot is not null) terms.Add(OverlayClause);
        if (!options.IncludeSuperseded && string.IsNullOrWhiteSpace(options.Revision)) terms.Add("r.superseded=0");
        if (options.AllowedCollections is not null)
        {
            var allowed = InClause(options.AllowedCollections.Distinct(StringComparer.Ordinal).Take(1000), "$acl", parameters);
            terms.Add(allowed.Length == 0 ? "0" : $"r.collection IN ({allowed})");
        }
        Add(options.Collection, "r.collection", "$collection");
        Add(options.DocumentType?.TrimStart('.').ToLowerInvariant(), "d.kind", "$kind");
        Add(options.Language is null || options.Language.Length == 0 ? null : NormalizeLanguage(options.Language), "r.language", "$language");
        Add(options.Revision, "r.revision", "$revision");
        if (!string.IsNullOrWhiteSpace(options.Equipment))
        {
            terms.Add("EXISTS (SELECT 1 FROM equipment e WHERE e.revision_id=r.id AND e.search_key=$equipment)");
            parameters.Add(("$equipment", IdentifierKey(options.Equipment.Trim())));
        }
        if (!string.IsNullOrWhiteSpace(options.Since))
        {
            terms.Add("r.date >= $since");
            parameters.Add(("$since", NormalizeDate(options.Since)));
        }
        if (!string.IsNullOrWhiteSpace(options.Until))
        {
            terms.Add("r.date <= $until");
            parameters.Add(("$until", NormalizeDate(options.Until)));
        }
        return new(string.Join(" AND ", terms), parameters);

        void Add(string? value, string column, string key)
        {
            if (string.IsNullOrWhiteSpace(value)) return;
            terms.Add($"{column}={key}");
            parameters.Add((key, value));
        }
    }

    private static string InClause(IEnumerable<string> items, string prefix, List<(string Name, object? Value)> parameters)
    {
        var keys = new List<string>();
        foreach (var value in items)
        {
            var key = prefix + keys.Count;
            parameters.Add((key, value));
            keys.Add(key);
        }
        return string.Join(',', keys);
    }

    private static (string[] Terms, string[] Identifiers) ParseTerms(string query)
    {
        if (query.Length > 2048) throw new ArgumentException("Search query exceeds 2048 characters.", nameof(query));
        var normalized = SearchText(query).Replace('\u2010', '-').Replace('\u2011', '-').Replace('\u2212', '-');
        var terms = SearchTokens().Matches(normalized).Select(match => match.Value.ToLowerInvariant()).Where(term => term.Length <= 100).Distinct().ToArray();
        var filtered = terms.Where(term => !TermStopWordList.Contains(' ' + term + ' ', StringComparison.Ordinal)).Take(24).ToArray();
        return (filtered.Length == 0 ? terms.Take(24).ToArray() : filtered,
            normalized.Length == 0 ? [] : EquipmentTokens().Matches(normalized).Select(match => match.Value).Distinct(StringComparer.OrdinalIgnoreCase).Take(12).ToArray());
    }

    private static string PhraseKey(string value)
    {
        var decomposed = value.Normalize(NormalizationForm.FormD).ToLowerInvariant();
        return " " + string.Join(' ', SearchTokens().Matches(new string(decomposed.Where(character =>
                CharUnicodeInfo.GetUnicodeCategory(character) != UnicodeCategory.NonSpacingMark).ToArray()))
            .Select(match => match.Value)) + " ";
    }

    private static SearchHit ReadHit(SqliteDataReader row, string excerpt, double score) =>
        new(row.GetString(0), row.GetString(1), row.GetString(2), row.GetString(3), excerpt, row.GetString(4), row.GetString(5),
            row.GetString(6), Number(row, 7), String(row, 8), row.GetString(9), String(row, 10), row.GetString(11), row.GetString(12),
            row.GetString(13), row.GetString(14), score, row.GetBoolean(15));

    private static string ShortExcerpt(string value) => value.Length <= 480 ? value : value[..480] + "…";
    private static string? String(SqliteDataReader row, int i) => row.IsDBNull(i) ? null : row.GetString(i);
    private static int? Number(SqliteDataReader row, int i) => row.IsDBNull(i) ? null : row.GetInt32(i);
    private sealed record QueryFilter(string Where, List<(string Name, object? Value)> Parameters);

    [GeneratedRegex(@"(?<![\p{L}\p{N}-])\p{L}{1,12}-?\d{2,}[\p{L}\p{N}]*(?:-[\p{L}\p{N}]+)*(?![\p{L}\p{N}-])", RegexOptions.CultureInvariant)]
    private static partial Regex EquipmentTokens();
}
