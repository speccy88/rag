using System.Globalization;
using System.Text;
using System.Text.Json;
using Microsoft.Data.Sqlite;
using static TechnicalKnowledgeBase.Storage.Schema;

namespace TechnicalKnowledgeBase.Storage;

public sealed partial class KnowledgeStore
{
    private const string ManifestName = "manifest.json";
    private const string SnapshotDirectory = "publications";
    private const string ActivePointer = "active.json";

    public NoteRecord SaveNote(NoteInput input)
    {
        if (string.IsNullOrWhiteSpace(input.Title)) throw new ArgumentException("Title is required.", nameof(input));
        Bound(input.Title, 300);
        Bound(input.Body, 250_000);
        Bound(input.Author, 100);
        Bound(input.Collection, 100);
        Bound(input.Equipment, 500);
        var tags = input.Tags?.Where(value => !string.IsNullOrWhiteSpace(value)).Select(value => Bound(value.Trim(), 100)).Distinct().Take(100).ToArray() ?? [];
        var id = input.Id ?? "note-" + Guid.NewGuid().ToString("N");
        if (!id.StartsWith("note-", StringComparison.Ordinal)) throw new ArgumentException("Invalid note identifier.", nameof(input));
        lock (writeGate)
        {
            using var db = Open(databasePath);
            using var tx = db.BeginTransaction();
            NoteRecord? old = null;
            using (var cmd = Command(db, "SELECT * FROM notes WHERE id=$id", tx, ("$id", id)))
            using (var row = cmd.ExecuteReader())
                if (row.Read()) old = Note(row);

            if (input.Id is not null && old is null) throw new KeyNotFoundException("Note is missing or has been deleted.");
            if (input.ExpectedVersion is not null && (old?.Version ?? 0) != input.ExpectedVersion)
                throw new InvalidOperationException("The note changed since it was loaded. Open the latest revision before editing.");
            var now = Now();
            var record = new NoteRecord(id, input.Title, input.Body, input.Author, NormalizeLanguage(input.Language), input.Collection,
                input.Equipment, tags, old?.CreatedAt ?? now, now, (old?.Version ?? 0) + 1);
            Execute(db, """
                INSERT OR IGNORE INTO documents VALUES($id,'','note');
                INSERT INTO notes(id,title,body,author,language,collection,equipment,tags,created_at,updated_at,version)
                    VALUES($id,$title,$body,$author,$language,$collection,$equipment,$tags,$created,$updated,$version)
                    ON CONFLICT(id) DO UPDATE SET title=excluded.title,body=excluded.body,author=excluded.author,language=excluded.language,
                        collection=excluded.collection,equipment=excluded.equipment,tags=excluded.tags,updated_at=excluded.updated_at,version=excluded.version;
                INSERT INTO note_history(id,version,json) VALUES($id,$version,$history);
                DELETE FROM revisions WHERE document_id=$id;
                """, tx, ("$id", id), ("$title", record.Title), ("$body", record.Body), ("$author", record.Author), ("$language", record.Language),
                ("$collection", record.Collection), ("$equipment", record.Equipment), ("$tags", JsonSerializer.Serialize(record.Tags)),
                ("$created", record.CreatedAt), ("$updated", record.UpdatedAt), ("$version", record.Version), ("$history", JsonSerializer.Serialize(record)));
            var revision = record.Version.ToString(CultureInfo.InvariantCulture);
            var evidence = DocumentExtraction.Paragraphs(record.Body, "Note", null, CancellationToken.None).ToArray();
            var revisionData = new RevisionData(RevisionIdentifier(id, revision), id, record.Title, "", "", "", StableHash(record.Body),
                DocumentExtraction.Fingerprint, record.Title, record.Collection, record.Language, revision, record.Equipment, now[..10], "indexed", null,
                false, JsonSerializer.Serialize(evidence), "{}");
            InsertRevision(db, tx, revisionData);
            var indexParts = evidence.ToList();
            if (record.Tags.Count > 0) indexParts.Add(new(string.Join(" | ", record.Tags), "Tags"));
            IndexEvidence(db, tx, revisionData, indexParts, [], CancellationToken.None);
            BumpIndex(db, tx);
            tx.Commit();
            return record;
        }
    }

    public IReadOnlyList<NoteRecord> ListNotes(string? collection = null)
    {
        using var db = Open(databasePath);
        using var cmd = Command(db, "SELECT * FROM notes WHERE ($collection IS NULL OR collection=$collection) ORDER BY updated_at DESC, id", null, ("$collection", collection));
        using var rows = cmd.ExecuteReader();
        var result = new List<NoteRecord>();
        while (rows.Read()) result.Add(Note(rows));
        return result;
    }

    public IReadOnlyList<NoteRecord> ListNoteHistory(string id)
    {
        using var db = Open(databasePath);
        using var cmd = Command(db, "SELECT json FROM note_history WHERE id=$id ORDER BY version DESC", null, ("$id", id));
        using var rows = cmd.ExecuteReader();
        var result = new List<NoteRecord>();
        while (rows.Read())
        {
            var record = JsonSerializer.Deserialize<NoteRecord>(rows.GetString(0));
            if (record is not null) result.Add(record);
        }
        return result;
    }

    public bool DeleteNote(string id)
    {
        lock (writeGate)
        {
            using var db = Open(databasePath);
            using var tx = db.BeginTransaction();
            if (Execute(db, "DELETE FROM documents WHERE id=$id AND kind='note'", tx, ("$id", id)) == 0) return false;
            Tombstone(db, tx, id);
            BumpIndex(db, tx);
            tx.Commit();
            return true;
        }
    }

    private static NoteRecord Note(SqliteDataReader row) => new(row.GetString(0), row.GetString(1), row.GetString(2), row.GetString(3),
        row.GetString(4), row.GetString(5), row.GetString(6), JsonSerializer.Deserialize<string[]>(row.GetString(7)) ?? [],
        row.GetString(8), row.GetString(9), row.GetInt32(10));

    public void SaveJob(JobRecord job)
    {
        using var db = Open(databasePath);
        Execute(db, """
            INSERT INTO jobs VALUES($id,$kind,$status,$message,$created,$updated)
            ON CONFLICT(id) DO UPDATE SET status=excluded.status,message=excluded.message,updated_at=excluded.updated_at
            """, null, ("$id", job.Id), ("$kind", job.Kind), ("$status", job.Status), ("$message", job.Message),
            ("$created", job.CreatedAt), ("$updated", job.UpdatedAt));
    }

    public IReadOnlyList<JobRecord> ListJobs(int limit = 100)
    {
        using var db = Open(databasePath);
        using var cmd = Command(db, "SELECT * FROM jobs ORDER BY updated_at DESC LIMIT $limit", null, ("$limit", Math.Clamp(limit, 1, 2000)));
        using var rows = cmd.ExecuteReader();
        var jobs = new List<JobRecord>();
        while (rows.Read()) jobs.Add(new(rows.GetString(0), rows.GetString(1), rows.GetString(2), rows.GetString(3), rows.GetString(4), rows.GetString(5)));
        return jobs;
    }

    public string GetSetting(string key, string fallback = "")
    {
        using var db = Open(databasePath);
        return Scalar(db, "SELECT value FROM configuration WHERE key=$key", null, ("$key", key)) as string ?? fallback;
    }

    public void SetSetting(string key, string value)
    {
        if (string.IsNullOrWhiteSpace(key) || key == "indexVersion") throw new ArgumentException("Invalid setting key.", nameof(key));
        using var db = Open(databasePath);
        Execute(db, "INSERT INTO configuration VALUES($key,$value) ON CONFLICT(key) DO UPDATE SET value=excluded.value", null, ("$key", key), ("$value", value));
    }

    public void Backup(string destination)
    {
        destination = Path.GetFullPath(destination);
        if (File.Exists(destination)) throw new IOException("Backup destination already exists.");
        Directory.CreateDirectory(Path.GetDirectoryName(destination)!);
        var stage = destination + "." + Guid.NewGuid().ToString("N") + ".staging";
        var localStage = Path.Combine(DirectoryPath, ".backup-" + Guid.NewGuid().ToString("N") + ".sqlite");
        try
        {
            using (var local = Open(databasePath))
            using (var copy = Open(localStage))
            {
                local.BackupDatabase(copy);
                Execute(copy, "PRAGMA journal_mode=DELETE");
                ValidateDatabase(copy);
            }
            CopyObject(localStage, stage, HashFile(localStage), CancellationToken.None);
            File.Move(stage, destination);
        }
        finally
        {
            File.Delete(stage);
            File.Delete(localStage);
        }
    }

    public void Restore(string backup)
    {
        var source = Path.GetFullPath(backup);
        if (source.Equals(databasePath, StringComparison.OrdinalIgnoreCase)) throw new IOException("Select a separate backup file.");
        lock (writeGate)
        {
            using var original = Open(source, readOnly: true);
            ValidateDatabase(original);
            using var local = Open(databasePath);
            original.BackupDatabase(local);
            BumpIndex(local, null);
        }
    }

    public SnapshotInfo CreateSnapshot(string destination, CancellationToken ct = default)
    {
        destination = Path.GetFullPath(destination);
        if (Directory.Exists(destination) || File.Exists(destination)) throw new IOException("Publication destination already exists.");
        var identifier = Guid.NewGuid().ToString("N");
        var stage = Path.Combine(DirectoryPath, ".export-" + identifier);
        var transfer = destination + "." + identifier + ".staging";
        Directory.CreateDirectory(stage);
        try
        {
            var database = Path.Combine(stage, DatabaseName);
            Backup(database);
            var files = new SortedDictionary<string, string>(StringComparer.Ordinal);
            string index;
            string[] fingerprints;
            using (var copy = Open(database))
            {
                Execute(copy, """
                    DELETE FROM documents WHERE kind='note';
                    DELETE FROM note_history;
                    DELETE FROM tombstones;
                    DELETE FROM jobs;
                    DELETE FROM configuration WHERE key <> 'indexVersion';
                    """);
                using (var command = Command(copy, "SELECT DISTINCT managed_path, relative_source, hash, filename FROM revisions"))
                using (var rows = command.ExecuteReader())
                    while (rows.Read())
                    {
                        ct.ThrowIfCancellationRequested();
                        var path = rows.GetString(0);
                        var relative = rows.GetString(1);
                        var hash = rows.GetString(2);
                        if (path.Length == 0)
                        {
                            if (relative.Length == 0) throw new InvalidDataException($"{rows.GetString(3)} needs a portable original or collection-relative mapping.");
                            continue;
                        }
                        if (files.ContainsKey(path)) continue;
                        CopyObject(CombineRelative(DirectoryPath, path), CombineRelative(stage, path), hash, ct);
                        files.Add(path, hash);
                    }
                Execute(copy, "UPDATE revisions SET original_path=''; DELETE FROM vector_profiles WHERE NOT EXISTS (SELECT 1 FROM vectors v WHERE v.fingerprint=vector_profiles.fingerprint); VACUUM;");
                Execute(copy, "INSERT INTO chunks_fts(chunks_fts,rank) VALUES('integrity-check',1)");
                fingerprints = VectorFingerprints(copy);
                index = (string)Scalar(copy, "SELECT value FROM configuration WHERE key='indexVersion'")!;
                ValidateDatabase(copy);
            }
            files.Add(DatabaseName, HashFile(database, ct));
            var manifest = new SnapshotInfo(Schema.Version, index, fingerprints, files);
            foreach (var (name, hash) in files)
                CopyObject(CombineRelative(stage, name), CombineRelative(transfer, name), hash, ct);
            WriteJson(Path.Combine(transfer, ManifestName), manifest);
            Directory.Move(transfer, destination);
            return manifest;
        }
        finally
        {
            if (Directory.Exists(stage)) Directory.Delete(stage, recursive: true);
            if (Directory.Exists(transfer)) Directory.Delete(transfer, recursive: true);
        }
    }

    public SnapshotInfo ActivateSnapshot(string source, IReadOnlySet<string>? requiredFingerprints = null, CancellationToken ct = default)
    {
        source = Path.GetFullPath(source);
        var manifest = ReadSnapshot(source);
        if (requiredFingerprints is not null && !requiredFingerprints.SetEquals(manifest.VectorFingerprints))
            throw new InvalidDataException("Publication vector fingerprints do not match the required model configuration.");
        var versions = Path.Combine(DirectoryPath, SnapshotDirectory);
        Directory.CreateDirectory(versions);
        var id = "v-" + StableHash(manifest.IndexVersion + "\n" + manifest.Files[DatabaseName]);
        var destination = Path.Combine(versions, id);
        lock (writeGate)
        {
            var stage = Path.Combine(versions, ".staging-" + Guid.NewGuid().ToString("N"));
            try
            {
                if (!Directory.Exists(destination))
                {
                    Directory.CreateDirectory(stage);
                    foreach (var (name, expected) in manifest.Files.OrderBy(file => file.Key, StringComparer.Ordinal))
                    {
                        ct.ThrowIfCancellationRequested();
                        CopyObject(CombineRelative(source, name), CombineRelative(stage, name), expected, ct);
                    }
                    WriteJson(Path.Combine(stage, ManifestName), manifest);
                    ValidateSnapshot(stage, manifest, ct);
                    Directory.Move(stage, destination);
                }
                else ValidateSnapshot(destination, manifest, ct);
                var previous = Path.GetFileName(Volatile.Read(ref publishedPath));
                if (!string.Equals(previous, id, StringComparison.Ordinal)) SetActivePointer(new ActiveSnapshot(id, previous));
                return manifest;
            }
            finally { if (Directory.Exists(stage)) Directory.Delete(stage, recursive: true); }
        }
    }

    public bool RollbackSnapshot(CancellationToken ct = default)
    {
        lock (writeGate)
        {
            var pointer = ReadPointer();
            if (pointer?.Current is null) return false;
            if (pointer.Previous is not null)
            {
                var previous = CombineRelative(Path.Combine(DirectoryPath, SnapshotDirectory), pointer.Previous);
                ValidateSnapshot(previous, ReadSnapshot(previous), ct);
            }
            SetActivePointer(new ActiveSnapshot(pointer.Previous, pointer.Current));
            return true;
        }
    }

    public void VerifyIntegrity()
    {
        using var db = Open(databasePath);
        ValidateDatabase(db);
        var active = Volatile.Read(ref publishedPath);
        if (active is not null) ValidateSnapshot(active, ReadSnapshot(active), CancellationToken.None);
    }

    private void LoadActiveSnapshot()
    {
        var pointer = ReadPointer();
        if (pointer?.Current is null) return;
        var directory = CombineRelative(Path.Combine(DirectoryPath, SnapshotDirectory), pointer.Current);
        var manifest = ReadSnapshot(directory);
        ValidateSnapshot(directory, manifest, CancellationToken.None);
        Volatile.Write(ref publishedPath, directory);
    }

    private ActiveSnapshot? ReadPointer()
    {
        var path = Path.Combine(DirectoryPath, ActivePointer);
        return File.Exists(path) ? JsonSerializer.Deserialize<ActiveSnapshot>(File.ReadAllText(path)) : null;
    }

    private void SetActivePointer(ActiveSnapshot pointer)
    {
        WriteJson(Path.Combine(DirectoryPath, ActivePointer), pointer);
        Volatile.Write(ref publishedPath, pointer.Current is null ? null : Path.Combine(DirectoryPath, SnapshotDirectory, pointer.Current));
    }

    private static SnapshotInfo ReadSnapshot(string directory)
    {
        var path = Path.Combine(directory, ManifestName);
        if (!File.Exists(path) || new FileInfo(path).Length > 32L * 1024 * 1024) throw new InvalidDataException("Missing or oversized publication manifest.");
        var manifest = JsonSerializer.Deserialize<SnapshotInfo>(File.ReadAllText(path)) ?? throw new InvalidDataException("Invalid publication manifest.");
        if (manifest.SchemaVersion != Schema.Version || string.IsNullOrWhiteSpace(manifest.IndexVersion) ||
            manifest.VectorFingerprints is null || manifest.Files is null || !manifest.Files.ContainsKey(DatabaseName))
            throw new InvalidDataException("Publication manifest has an incompatible schema or an incomplete file list.");
        foreach (var (name, hash) in manifest.Files)
        {
            ValidateRelative(name);
            if (name != DatabaseName && !name.StartsWith("objects/", StringComparison.Ordinal) ||
                hash is null || hash.Length != 64 || hash.Any(character => !char.IsAsciiHexDigit(character)))
                throw new InvalidDataException("Publication contains an unsupported path or hash.");
        }
        return manifest;
    }

    private static void ValidateSnapshot(string directory, SnapshotInfo manifest, CancellationToken ct)
    {
        foreach (var (name, hash) in manifest.Files)
        {
            ct.ThrowIfCancellationRequested();
            if (HashFile(CombineRelative(directory, name), ct) != hash) throw new InvalidDataException($"Publication hash mismatch for {name}.");
        }
        using var db = Open(Path.Combine(directory, DatabaseName), readOnly: true);
        ValidateDatabase(db);
        if (!manifest.VectorFingerprints.Order(StringComparer.Ordinal).SequenceEqual(VectorFingerprints(db), StringComparer.Ordinal))
            throw new InvalidDataException("Manifest and SQLite store have different vector fingerprints.");
        using var cmd = Command(db, "SELECT DISTINCT managed_path,relative_source,hash FROM revisions");
        using var rows = cmd.ExecuteReader();
        while (rows.Read())
        {
            var managed = rows.GetString(0);
            var relative = rows.GetString(1);
            if (managed.Length == 0 && relative.Length == 0 || managed.Length > 0 &&
                (!manifest.Files.TryGetValue(managed, out var mapped) || mapped != rows.GetString(2)))
                throw new InvalidDataException("A revision lacks a valid portable source mapping.");
            if (relative.Length > 0) ValidateRelative(relative);
        }
    }

    private static string[] VectorFingerprints(SqliteConnection db)
    {
        using var cmd = Command(db, "SELECT DISTINCT fingerprint FROM vectors ORDER BY fingerprint COLLATE BINARY");
        using var rows = cmd.ExecuteReader();
        var result = new List<string>();
        while (rows.Read()) result.Add(rows.GetString(0));
        return result.ToArray();
    }

    private static void ValidateDatabase(SqliteConnection db)
    {
        if (Convert.ToInt32(Scalar(db, "PRAGMA user_version"), CultureInfo.InvariantCulture) != Schema.Version ||
            !string.Equals(Scalar(db, "PRAGMA integrity_check") as string, "ok", StringComparison.Ordinal) ||
            Scalar(db, "PRAGMA foreign_key_check") is not null)
            throw new InvalidDataException("Database integrity check did not pass.");
        if (Scalar(db, "SELECT 1 FROM vectors v JOIN vector_profiles p ON p.fingerprint=v.fingerprint WHERE length(v.values_blob)<>p.dimension*4 LIMIT 1") is not null)
            throw new InvalidDataException("Database contains invalid vector dimensions.");
    }

    private static void WriteJson<T>(string destination, T value)
    {
        var temp = destination + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            using (var stream = new FileStream(temp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                JsonSerializer.Serialize(stream, value, new JsonSerializerOptions { WriteIndented = true });
                stream.Flush(flushToDisk: true);
            }
            File.Move(temp, destination, overwrite: true);
        }
        finally { File.Delete(temp); }
    }

    private static string CombineRelative(string root, string relative)
    {
        ValidateRelative(relative);
        return Path.GetFullPath(Path.Combine(root, relative));
    }

    private static void ValidateRelative(string relative)
    {
        if (string.IsNullOrWhiteSpace(relative) || Path.IsPathRooted(relative) || relative.Contains(':') ||
            relative.Split(['/', '\\']).Any(segment => segment.Length == 0 || segment == "." || segment == ".."))
            throw new InvalidDataException("Publication contains an invalid relative path.");
    }

    private sealed record ActiveSnapshot(string? Current, string? Previous);
}
