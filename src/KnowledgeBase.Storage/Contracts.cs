namespace TechnicalKnowledgeBase.Storage;

public sealed record ImportOptions(
    string? Collection = null, string? Language = null, string? Equipment = null,
    string? Revision = null, string? Date = null, string? Title = null,
    bool CopyOriginal = true, string? DocumentId = null, bool? Superseded = null,
    string? RelativeSource = null);

public sealed record ImportResult(
    string DocumentId, string RevisionId, string Filename, string Hash,
    string Status, int Chunks, string? Message = null);

public sealed record SearchOptions(
    int Limit = 20, string? Collection = null, string? Equipment = null,
    string? DocumentType = null, string? Language = null, string? Since = null,
    string? Until = null, string? Revision = null, bool IncludeSuperseded = false,
    IReadOnlyList<string>? AllowedCollections = null);

public sealed record SearchHit(
    string AnchorId, string DocumentId, string RevisionId, string Title, string Excerpt,
    string Text, string Language, string Revision, int? Page, string? PrintedPage,
    string Section, string? Cell, string Collection, string Equipment, string DocumentType,
    string Date, double Score, bool Superseded);

public sealed record SourceAnchor(
    string AnchorId, string DocumentId, string RevisionId, string Filename, string Path,
    string Hash, string Title, string Text, string Language, string Revision, int? Page,
    string? PrintedPage, string Section, string? Cell, string Collection, string DocumentType,
    string Status, int TextOffset, string? BoundsJson, bool Superseded, string? FigureJson);

public sealed record NoteInput(
    string Title, string Body, string? Id = null, string Author = "Local user",
    string Language = "en", string Collection = "Notes", string Equipment = "",
    IReadOnlyList<string>? Tags = null, int? ExpectedVersion = null);

public sealed record NoteRecord(
    string Id, string Title, string Body, string Author, string Language, string Collection,
    string Equipment, IReadOnlyList<string> Tags, string CreatedAt, string UpdatedAt, int Version);

public sealed record FactResult(
    string Id, string Key, string Value, string Unit, string Conditions, string Verification,
    string Equipment, string SourceAnchorId, string Revision, string RevisionId,
    string Collection, bool Superseded, IReadOnlyList<string> Aliases,
    string? Cell = null, int? Page = null, string? Section = null, string? Language = null);

public sealed record SemanticCandidate(SearchHit Hit, string Text, bool Writable = true);
public sealed record StoredVector(SearchHit Hit, float[] Values, int Ordinal = 0);

public sealed record JobRecord(string Id, string Kind, string Status, string Message, string CreatedAt, string UpdatedAt);
public sealed record SnapshotInfo(int SchemaVersion, string IndexVersion, IReadOnlyList<string> VectorFingerprints, IReadOnlyDictionary<string, string> Files);

public sealed record StorageOptions(
    string? TesseractPath = null, string? TesseractData = null,
    IReadOnlyDictionary<string, string>? SourceRoots = null,
    long MaximumImportBytes = 150L * 1024 * 1024);
