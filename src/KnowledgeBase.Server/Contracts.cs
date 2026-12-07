using TechnicalKnowledgeBase.Storage;

namespace TechnicalKnowledgeBase.Server;

internal sealed record SearchRequest(
    string Query, string Mode = "hybrid", string Answer = "extractive", string Language = "en",
    int Limit = 12, string? Collection = null, string? Equipment = null, string? DocumentType = null,
    string? SourceLanguage = null, string? Since = null, string? Until = null,
    string? Revision = null, bool IncludeSuperseded = false, string? Generator = null)
{
    public SearchOptions Options(IReadOnlyList<string>? allowed, int? limit = null) =>
        new(limit ?? Math.Clamp(Limit, 1, 50), Collection, Equipment, DocumentType,
            SourceLanguage, Since, Until, Revision, IncludeSuperseded, allowed);

    public bool French => Language.Equals("fr", StringComparison.OrdinalIgnoreCase);
}

internal sealed record SearchResponse(
    string RequestedMode, string EffectiveMode, string IndexVersion, string? Warning,
    AnswerResult Answer, IReadOnlyList<CitedHit> Sources, SearchTiming Timing)
{
    public string? RankingProfile => EffectiveMode == "hybrid" ? HybridRanking.Profile : null;
}
internal sealed record CitedHit(string Citation, SearchHit Hit);
internal sealed record AnswerResult(string Kind, string Text, IReadOnlyList<string> Citations, bool Abstained);
internal sealed record SearchTiming(double Bm25Ms, double EmbeddingMs, double VectorMs, double AnswerMs, double TotalMs);
internal sealed record ImportBatch(string[] Paths, ImportOptions? Options = null, bool ApprovedFolders = false);
internal sealed record SnapshotRequest(string Path);
internal sealed record ModelArtifact(string File, string Sha256, long Bytes, string? Url = null);
internal sealed record ModelDefinition(string Id, string Name, string Role, string Languages, string License,
    string Revision, ModelArtifact[] Files, string? Architecture = null);
internal sealed record ModelStatus(ModelDefinition Definition, string Status, long InstalledBytes, long DownloadedBytes);
internal sealed record LanIdentity(string Name, string TokenSha256, string[] Collections);
internal sealed record LanProfile(int Port, string CertificatePath, LanIdentity[] Identities);
