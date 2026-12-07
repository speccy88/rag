using System.Diagnostics;
using System.Globalization;
using System.Text;
using System.Text.RegularExpressions;
using TechnicalKnowledgeBase.Storage;

namespace TechnicalKnowledgeBase.Server;

internal sealed partial class SearchService(KnowledgeStore store, EmbeddingService embeddings)
{
    private static readonly HashSet<string> StopWords = new(
        "the a an and or of on for is at in was what which where when how does do it can un une des de du le la les et au aux ou est sont pour sur dans que quel quelle quels quelles comment avec en d l à ce cette".Split(' '));

    public SearchResponse Search(SearchRequest request, IReadOnlyList<string>? allowed, CancellationToken cancellation)
    {
        var timer = Stopwatch.StartNew();
        var version = store.IndexVersion;
        var options = request.Options(allowed, Math.Max(request.Limit, 40));
        var lexical = request.Mode != "vector" || !embeddings.IsPresent
            ? store.Search(request.Query, options, cancellation).ToArray()
            : [];
        var bmMs = timer.Elapsed.TotalMilliseconds;
        var (semantic, embedMs, vectorMs) = request.Mode != "bm25"
            ? embeddings.Search(request.Query, options, cancellation)
            : ([], 0d, 0d);
        var effective = request.Mode;
        if (request.Mode != "bm25" && semantic.Length == 0)
        {
            effective = "bm25";
            if (request.Mode == "vector" && embeddings.IsPresent)
            {
                var fallback = Stopwatch.StartNew();
                lexical = store.Search(request.Query, options, cancellation).ToArray();
                bmMs += fallback.Elapsed.TotalMilliseconds;
            }
        }
        var ranked = effective switch
        {
            "hybrid" => Fuse(lexical, semantic, embeddings.IsGranite, request.Limit),
            "vector" => semantic,
            _ => lexical
        };
        var answerTimer = Stopwatch.StartNew();
        var warning = request.Mode == "bm25" ? null : embeddings.Warning;
        if (request.Mode != "bm25" && semantic.Length == 0 && warning is null)
            warning = request.French ? "Aucun vecteur accessible. Résultats BM25." : "No accessible vectors. Showing BM25.";

        var hits = ranked.DistinctBy(hit => (hit.DocumentId, hit.RevisionId, hit.Page, hit.Cell, hit.Text))
            .Take(Math.Clamp(request.Limit, 1, 50)).ToList();
        IReadOnlyList<FactResult> facts = request.Answer == "facts" ? store.LookupFacts(request.Query, options) : [];
        foreach (var fact in facts)
        {
            if (hits.Any(hit => hit.AnchorId == fact.SourceAnchorId)) continue;
            var source = store.GetSource(fact.SourceAnchorId, allowed);
            if (source is null) continue;
            hits.Add(new SearchHit(source.AnchorId, source.DocumentId, source.RevisionId, source.Title,
                source.Text, source.Text, source.Language, source.Revision, source.Page, source.PrintedPage,
                source.Section, source.Cell, source.Collection, fact.Equipment, source.DocumentType, "", 0, source.Superseded));
        }
        var cited = hits.Select((hit, index) => new CitedHit($"S{index + 1}", hit)).ToArray();
        var answer = request.Answer == "document-summary"
            ? SectionSummary(request, cited, allowed)
            : MakeAnswer(request, cited, facts);
        if (store.IndexVersion != version)
        {
            warning = request.French ? "L’index a changé pendant la recherche. Relancez la requête." :
                "The index changed during this search. Run the query again.";
            cited = [];
            answer = Abstain(request);
        }
        return new SearchResponse(request.Mode, effective, version, warning, answer, cited,
            new SearchTiming(bmMs, embedMs, vectorMs, answerTimer.Elapsed.TotalMilliseconds, timer.Elapsed.TotalMilliseconds));
    }

    private static SearchHit[] Fuse(IReadOnlyList<SearchHit> lexical, IReadOnlyList<SearchHit> semantic, bool granite, int requested) =>
        lexical.Take(granite ? Math.Max(10, requested) : 40).Select((hit, rank) => (Hit: hit, Score: (granite ? 0.05 : 1d) / ((granite ? 12 : 60) + rank + 1)))
            .Concat(semantic.Take(granite ? Math.Max(10, requested) : 40).Select((hit, rank) => (Hit: hit, Score: 1d / ((granite ? 12 : 60) + rank + 1))))
            .GroupBy(item => item.Hit.AnchorId)
            .Select(group => group.First().Hit with { Score = group.Sum(item => item.Score) })
            .OrderByDescending(hit => hit.Score).ThenBy(hit => hit.AnchorId, StringComparer.Ordinal).ToArray();

    private AnswerResult SectionSummary(SearchRequest request, CitedHit[] sources, IReadOnlyList<string>? allowed)
    {
        if (sources.Length == 0) return Abstain(request);
        var first = sources[0];
        var key = "section-extractive-lead-v1/" + first.Hit.AnchorId;
        var cached = store.GetSummary(first.Hit.RevisionId, key, allowed);
        if (cached is null)
        {
            cached = string.Join(Environment.NewLine, SentenceBreak().Split(first.Hit.Text)
                .Select(sentence => sentence.Trim()).Where(sentence => sentence.Length is >= 12 and <= 800)
                .Distinct().Take(4));
            if (cached.Length == 0) return Abstain(request);
            store.SaveSummary(first.Hit.RevisionId, key, cached);
        }
        return new(request.Answer, $"{cached} [{first.Citation}]", [first.Citation], false);
    }

    private static AnswerResult MakeAnswer(SearchRequest request, CitedHit[] sources, IReadOnlyList<FactResult> facts)
    {
        if (request.Answer is "sources" or "generate") return new(request.Answer, "", [], false);
        if (request.Answer == "facts")
        {
            var citations = sources.ToDictionary(source => source.Hit.AnchorId, source => source.Citation);
            var available = facts.Where(fact => citations.ContainsKey(fact.SourceAnchorId)).ToArray();
            if (available.Length == 0) return Abstain(request);
            var lines = available.Select(fact =>
                $"{fact.Equipment} · {fact.Key} · {fact.Value} {fact.Unit}" +
                (string.IsNullOrWhiteSpace(fact.Conditions) ? "" : $" · {fact.Conditions}") +
                $" · {fact.Revision} · {fact.Verification}" +
                (fact.Superseded ? (request.French ? " · archivée" : " · superseded") : "") +
                $" [{citations[fact.SourceAnchorId]}]").ToList();
            if (available.Length == 1 && TryConvert(request, available[0]) is { } conversion)
                lines.Add($"{conversion} [{citations[available[0].SourceAnchorId]}]");
            if (available.Select(fact => NormalizeNumber(fact.Value) + " " + fact.Unit).Distinct().Skip(1).Any())
                lines.Insert(0, request.French ? "Les valeurs retournées diffèrent. Vérifiez les conditions et les révisions." :
                    "Returned values differ. Check conditions and revisions.");
            return new("facts", string.Join(Environment.NewLine, lines),
                available.Select(fact => citations[fact.SourceAnchorId]).Distinct().ToArray(), false);
        }
        if (request.Answer is not ("extractive" or "summary" or "document-summary"))
            return Abstain(request);
        var queryTerms = Terms(request.Query);
        var candidates = sources.Take(request.Answer == "document-summary" ? 1 : 7)
            .SelectMany((source, rank) => SentenceBreak().Split(source.Hit.Text)
                .Select(text => text.Trim()).Where(text => text.Length is >= 12 and <= 800)
                .Select(text => new Sentence(source.Citation, text, Terms(text), rank)))
            .DistinctBy(candidate => candidate.Text)
            .ToArray();
        var chosen = new List<Sentence>();
        var maximum = request.Answer == "extractive" ? 2 : 4;
        while (chosen.Count < maximum)
        {
            var best = candidates.Where(candidate => !chosen.Contains(candidate))
                .Select(candidate => (Candidate: candidate,
                    Relevance: candidate.Terms.Count(queryTerms.Contains),
                    Score: candidate.Terms.Count(queryTerms.Contains) * 2d + 1d / (1 + candidate.Rank) -
                        3d * chosen.Select(other => Overlap(candidate.Terms, other.Terms)).DefaultIfEmpty(0).Max()))
                .OrderByDescending(candidate => candidate.Score).FirstOrDefault();
            if (best.Candidate is null || best.Score <= 0 || (request.Answer == "extractive" && best.Relevance == 0)) break;
            chosen.Add(best.Candidate);
        }
        if (chosen.Count == 0) return Abstain(request);
        return new(request.Answer,
            string.Join(Environment.NewLine, chosen.Select(sentence => $"{sentence.Text} [{sentence.Citation}]")),
            chosen.Select(sentence => sentence.Citation).Distinct().ToArray(), false);
    }

    private static string? TryConvert(SearchRequest request, FactResult fact)
    {
        var match = Conversion().Match(request.Query);
        if (!match.Success || !decimal.TryParse(NormalizeNumber(fact.Value), NumberStyles.AllowDecimalPoint |
            NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var value))
            return null;
        var unit = match.Groups[1].Value.ToLowerInvariant();
        var toKpa = new Dictionary<string, decimal> { ["bar"] = 100, ["kpa"] = 1, ["mpa"] = 1000, ["pa"] = 0.001m };
        var from = fact.Unit.ToLowerInvariant();
        if (!toKpa.TryGetValue(from, out var factor) || !toKpa.TryGetValue(unit, out var divisor)) return null;
        var culture = request.French ? CultureInfo.GetCultureInfo("fr-CA") : CultureInfo.InvariantCulture;
        var displayUnit = unit switch { "kpa" => "kPa", "mpa" => "MPa", "pa" => "Pa", _ => unit };
        var result = value * factor / divisor;
        return $"{fact.Value} {fact.Unit} × {(factor / divisor).ToString("G", culture)} = {result.ToString("G", culture)} {displayUnit}";
    }

    private static string NormalizeNumber(string value) => value.Trim().Replace(',', '.').Replace('−', '-');
    private static AnswerResult Abstain(SearchRequest request) => new(request.Answer, request.French
        ? "Les sources accessibles ne suffisent pas pour fournir une réponse."
        : "The accessible evidence is insufficient for an answer.", [], true);
    private static HashSet<string> Terms(string text)
    {
        var normalized = string.Concat(text.ToLowerInvariant().Normalize(NormalizationForm.FormD)
            .Where(character => CharUnicodeInfo.GetUnicodeCategory(character) != UnicodeCategory.NonSpacingMark));
        return Words().Matches(normalized).Select(match => match.Value)
            .Where(word => word.Length > 1 && !StopWords.Contains(word)).ToHashSet();
    }
    private static double Overlap(HashSet<string> first, HashSet<string> second) =>
        (double)first.Count(second.Contains) / Math.Max(1, first.Count + second.Count - first.Count(second.Contains));
    private sealed record Sentence(string Citation, string Text, HashSet<string> Terms, int Rank);
    [GeneratedRegex(@"(?<=[.!?])\s+(?=[\p{Lu}])|\r?\n+")] private static partial Regex SentenceBreak();
    [GeneratedRegex(@"[\p{L}\p{N}]+")] private static partial Regex Words();
    [GeneratedRegex(@"\b(?:in|en|to|vers)\s+(kPa|MPa|Pa|bar)\s*[?.!]?\s*$", RegexOptions.IgnoreCase)]
    private static partial Regex Conversion();
}
