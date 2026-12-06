using Microsoft.Data.Sqlite;

namespace TechnicalKnowledgeBase.Storage;

internal static class Schema
{
    public const int Version = 2;

    public static void Initialize(SqliteConnection db)
    {
        var version = Convert.ToInt32(Scalar(db, "PRAGMA user_version"));
        if (version == Version) return;
        if (version == 1)
        {
            using var migration = db.BeginTransaction();
            Execute(db, """
                ALTER TABLE facts ADD COLUMN cell TEXT;
                ALTER TABLE facts ADD COLUMN page INTEGER;
                ALTER TABLE facts ADD COLUMN section TEXT;
                PRAGMA user_version=2;
                """, migration);
            migration.Commit();
            return;
        }
        if (version != 0) throw new InvalidDataException($"Database schema {version} is incompatible with schema {Version}.");
        using var tx = db.BeginTransaction();
        Execute(db, """
            CREATE TABLE configuration(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            INSERT INTO configuration VALUES('indexVersion', 'initial');
            CREATE TABLE documents(id TEXT PRIMARY KEY, family TEXT NOT NULL, kind TEXT NOT NULL);
            CREATE TABLE tombstones(id TEXT PRIMARY KEY, deleted_at TEXT NOT NULL);
            CREATE TABLE revisions(
                id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                filename TEXT NOT NULL, original_path TEXT NOT NULL, managed_path TEXT NOT NULL,
                relative_source TEXT NOT NULL, hash TEXT NOT NULL, fingerprint TEXT NOT NULL,
                title TEXT NOT NULL, collection TEXT NOT NULL, language TEXT NOT NULL, revision TEXT NOT NULL,
                equipment TEXT NOT NULL, date TEXT NOT NULL, imported_at TEXT NOT NULL, status TEXT NOT NULL,
                message TEXT, superseded INTEGER NOT NULL CHECK(superseded IN (0,1)), raw_extraction TEXT NOT NULL,
                sidecar TEXT NOT NULL);
            CREATE INDEX revisions_filters ON revisions(collection, superseded, language, date);
            CREATE INDEX revisions_document ON revisions(document_id);
            CREATE INDEX revisions_hash ON revisions(hash);
            CREATE INDEX revisions_path ON revisions(original_path COLLATE NOCASE);
            CREATE TABLE equipment(
                revision_id TEXT NOT NULL REFERENCES revisions(id) ON DELETE CASCADE,
                value TEXT NOT NULL, search_key TEXT NOT NULL, PRIMARY KEY(revision_id, search_key));
            CREATE INDEX equipment_exact ON equipment(search_key, revision_id);
            CREATE TABLE sections(
                id TEXT PRIMARY KEY, revision_id TEXT NOT NULL REFERENCES revisions(id) ON DELETE CASCADE,
                page INTEGER, path TEXT NOT NULL);
            CREATE TABLE anchors(
                id TEXT PRIMARY KEY, revision_id TEXT NOT NULL REFERENCES revisions(id) ON DELETE CASCADE,
                section_id TEXT NOT NULL REFERENCES sections(id) ON DELETE CASCADE,
                page INTEGER, printed_page TEXT, section TEXT NOT NULL, cell TEXT,
                offset INTEGER NOT NULL, raw_text TEXT NOT NULL, bounds TEXT, figure TEXT);
            CREATE INDEX anchors_revision ON anchors(revision_id);
            CREATE TABLE chunks(
                id INTEGER PRIMARY KEY, anchor_id TEXT NOT NULL UNIQUE REFERENCES anchors(id) ON DELETE CASCADE,
                title TEXT NOT NULL, body TEXT NOT NULL, equipment TEXT NOT NULL, section TEXT NOT NULL);
            CREATE VIRTUAL TABLE chunks_fts USING fts5(title, body, equipment, section,
                content='chunks', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
            CREATE TRIGGER chunks_insert AFTER INSERT ON chunks BEGIN
                INSERT INTO chunks_fts(rowid, title, body, equipment, section)
                VALUES(new.id, new.title, new.body, new.equipment, new.section);
            END;
            CREATE TRIGGER chunks_delete AFTER DELETE ON chunks BEGIN
                INSERT INTO chunks_fts(chunks_fts, rowid, title, body, equipment, section)
                VALUES('delete', old.id, old.title, old.body, old.equipment, old.section);
            END;
            CREATE TRIGGER chunks_update AFTER UPDATE ON chunks BEGIN
                INSERT INTO chunks_fts(chunks_fts, rowid, title, body, equipment, section)
                VALUES('delete', old.id, old.title, old.body, old.equipment, old.section);
                INSERT INTO chunks_fts(rowid, title, body, equipment, section)
                VALUES(new.id, new.title, new.body, new.equipment, new.section);
            END;
            CREATE TABLE vector_profiles(fingerprint TEXT PRIMARY KEY, dimension INTEGER NOT NULL CHECK(dimension BETWEEN 1 AND 8192));
            CREATE TABLE vectors(
                anchor_id TEXT NOT NULL REFERENCES anchors(id) ON DELETE CASCADE,
                fingerprint TEXT NOT NULL REFERENCES vector_profiles(fingerprint) ON DELETE CASCADE,
                ordinal INTEGER NOT NULL, values_blob BLOB NOT NULL,
                PRIMARY KEY(anchor_id, fingerprint, ordinal));
            CREATE INDEX vectors_profile ON vectors(fingerprint, anchor_id);
            CREATE TABLE facts(
                id TEXT PRIMARY KEY, anchor_id TEXT NOT NULL REFERENCES anchors(id) ON DELETE CASCADE,
                key TEXT NOT NULL, value TEXT NOT NULL, unit TEXT NOT NULL, conditions TEXT NOT NULL,
                equipment TEXT NOT NULL, verification TEXT NOT NULL, aliases TEXT NOT NULL,
                cell TEXT, page INTEGER, section TEXT);
            CREATE INDEX facts_anchor ON facts(anchor_id);
            CREATE TABLE summaries(
                revision_id TEXT NOT NULL REFERENCES revisions(id) ON DELETE CASCADE,
                config TEXT NOT NULL, content TEXT NOT NULL, PRIMARY KEY(revision_id, config));
            CREATE TABLE notes(
                id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE, title TEXT NOT NULL,
                body TEXT NOT NULL, author TEXT NOT NULL, language TEXT NOT NULL, collection TEXT NOT NULL,
                equipment TEXT NOT NULL, tags TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                version INTEGER NOT NULL);
            CREATE TABLE note_history(id TEXT NOT NULL, version INTEGER NOT NULL, json TEXT NOT NULL,
                PRIMARY KEY(id,version));
            CREATE TABLE jobs(id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL, message TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            PRAGMA user_version=2;
            """, tx);
        tx.Commit();
    }

    public static SqliteCommand Command(SqliteConnection db, string query, SqliteTransaction? tx = null,
        params (string Name, object? Value)[] args)
    {
        var cmd = db.CreateCommand();
        cmd.CommandText = query;
        cmd.Transaction = tx;
        foreach (var (name, value) in args) cmd.Parameters.AddWithValue(name, value ?? DBNull.Value);
        return cmd;
    }

    public static int Execute(SqliteConnection db, string query, SqliteTransaction? tx = null,
        params (string Name, object? Value)[] args)
    {
        using var cmd = Command(db, query, tx, args);
        return cmd.ExecuteNonQuery();
    }

    public static object? Scalar(SqliteConnection db, string query, SqliteTransaction? tx = null,
        params (string Name, object? Value)[] args)
    {
        using var cmd = Command(db, query, tx, args);
        return cmd.ExecuteScalar();
    }
}
