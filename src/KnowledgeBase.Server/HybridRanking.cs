using System.Globalization;
using System.Text;
using System.Text.RegularExpressions;
using TechnicalKnowledgeBase.Storage;

namespace TechnicalKnowledgeBase.Server;

internal static partial class HybridRanking
{
    public const string Profile = "rrf12-depth40-industrial-en-fr-v1";
    private const double RankConstant = 12;

    // These concepts add bounded ranking evidence. A related word never substitutes
    // for a source quotation, value, equipment identifier, or hard filter.
    private static readonly string[][] Concepts =
    [
        ["pressure", "pressures", "pression", "pressions"], ["nominal", "nominale", "nominales", "rated"],
        ["cutoff", "coupure", "shutdown", "trip", "seuil", "threshold"], ["high limit", "upper", "haute"],
        ["temperature", "temperatures"], ["lowest", "minimum", "minimale", "minimal"],
        ["idle", "arret", "hors service"], ["tank", "cuve", "reservoir"],
        ["capacity", "capacite", "hold", "contient"], ["usable", "utile", "utiles"],
        ["volume"], ["dead", "mort"], ["first", "premier", "abord"],
        ["fault", "alarm", "alarme", "defaut"], ["startup", "demarrage", "starting"],
        ["inspect", "examiner", "inspecter", "examined"], ["flow", "debit"],
        ["graph", "plot", "curve", "courbe"], ["register", "registre"], ["emplacement", "location"],
        ["current", "courant"], ["manual", "manuel"], ["guide"], ["reference"], ["revision", "rev"],
        ["voltage", "tension"]
    ];

    // Ranks have comparable units across FTS5 (lower is better) and cosine (higher is
    // better). Each branch contributes at most one point per anchor, including rank 1.
    public static SearchHit[] Rank(string query, IReadOnlyList<SearchHit> lexical, IReadOnlyList<SearchHit> semantic,
        string? explicitLanguageFilter = null)
    {
        var normalized = NormalizeWords(query);
        var language = string.IsNullOrWhiteSpace(explicitLanguageFilter) ? PreferredSourceLanguage(normalized) : null;
        var concepts = Concepts.Where(group => IncludesAny(normalized, group)).ToArray();
        var identifiers = Identifiers(query);
        var number = SectionRequest().Match(query).Groups[1].Value;
        var code = FaultCodeRequest().Match(normalized).Groups[1].Value;
        var titlePage = TitlePageRequest().IsMatch(normalized);
        var scores = new Dictionary<string, (SearchHit Hit, double Score)>(StringComparer.Ordinal);
        AddRanks(lexical);
        AddRanks(semantic);
        return scores.Values.Select(item =>
        {
            var hit = item.Hit;
            var score = item.Score;
            if (language is not null && language.Equals(hit.Language.Split('-')[0], StringComparison.OrdinalIgnoreCase))
                score += 1;
            if (identifiers.Count > 0)
                score += .7 * Identifiers(hit.Equipment + " " + hit.Title).Count(identifiers.Contains) / identifiers.Count;
            if (concepts.Length > 0)
            {
                var source = NormalizeWords(hit.Text + " " + hit.Section);
                score += .75 * concepts.Count(group => IncludesAny(source, group)) / concepts.Length;
            }
            if (number.Length > 0 && HeadingNumber().Matches(hit.Text).Any(match => match.Groups[1].Value == number))
                score += 1;
            if (titlePage && hit.Page is >= 1 and <= 4) score += 1;
            if (code.Length > 0 && Word().Matches(hit.Text).Any(match => match.Value == code)) score += 1;
            return hit with { Score = score };
        }).OrderByDescending(hit => hit.Score).ThenBy(hit => hit.AnchorId, StringComparer.Ordinal).ToArray();

        void AddRanks(IReadOnlyList<SearchHit> hits)
        {
            for (var rank = 0; rank < hits.Count; rank++)
            {
                var hit = hits[rank];
                var contribution = (RankConstant + 1) / (RankConstant + rank + 1);
                if (scores.TryGetValue(hit.AnchorId, out var prior))
                    scores[hit.AnchorId] = (prior.Hit, prior.Score + contribution);
                else
                    scores.Add(hit.AnchorId, (hit, contribution));
            }
        }
    }

    private static bool IncludesAny(string normalized, string[] group) =>
        group.Any(term => normalized.Contains(" " + term + " ", StringComparison.Ordinal));

    private static HashSet<string> Identifiers(string text) =>
        IdToken().Matches(text.Replace('\u2010', '-').Replace('\u2011', '-').Replace('\u2212', '-')).Select(match => match.Value)
            .Where(value => value.Length >= 3 && value.Any(char.IsLetter) && value.Any(char.IsDigit))
            .ToHashSet(StringComparer.OrdinalIgnoreCase);

    private static string NormalizeWords(string value)
    {
        var decomposed = value.ToLowerInvariant().Normalize(NormalizationForm.FormD);
        var result = new StringBuilder(decomposed.Length + 2).Append(' ');
        foreach (var character in decomposed)
        {
            if (CharUnicodeInfo.GetUnicodeCategory(character) == UnicodeCategory.NonSpacingMark) continue;
            if (char.IsLetterOrDigit(character)) result.Append(character);
            else if (result[^1] != ' ') result.Append(' ');
        }
        if (result[^1] != ' ') result.Append(' ');
        return result.ToString();
    }

    // A source-language cue must modify a document noun. The language of the question
    // or an instruction such as "reply in French" does not select the evidence language.
    private const string Language = @"(?<lang>english|french|anglais(?:e)?|francais(?:e)?)";
    private const string Document = @"(?:user manual|manuel de l utilisateur|manual|manuel|guide|record|releve|document|fiche|datasheet|source|edition|version|register|registre|report|rapport|notice|procedure|instructions?)";
    private const string Modifier = @"(?:quick|rapide|user|technique|techniques|utilisateur|original|originale|installation|programming|maintenance|[a-z]*[0-9][a-z0-9]*)";
    private static string? PreferredSourceLanguage(string normalized)
    {
        if (CoordinatedLanguages().IsMatch(normalized)) return null;
        var languages = BeforeDocument().Matches(normalized).Concat(AfterDocument().Matches(normalized))
            .Select(match => match.Groups["lang"].Value is "english" or "anglais" or "anglaise" ? "en" : "fr")
            .Distinct(StringComparer.Ordinal).ToArray();
        return languages.Length == 1 ? languages[0] : null;
    }

    [GeneratedRegex(@"\b" + Language + " (?:" + Modifier + " ){0,3}" + Document + @"\b")]
    private static partial Regex BeforeDocument();
    [GeneratedRegex(@"\b" + Document + "(?: " + Modifier + "){0,3} (?:in |en )?" + Language + @"\b")]
    private static partial Regex AfterDocument();
    [GeneratedRegex(@"\b" + Language + " (?:and|or|et|ou) " + Language + @"\b")]
    private static partial Regex CoordinatedLanguages();
    [GeneratedRegex(@"\b(?:section|chapitre|chapter|paragraphe)\s+(\d+(?:\.\d+)+)\b", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant)]
    private static partial Regex SectionRequest();
    [GeneratedRegex(@"^[^\S\r\n]*(\d+(?:\.\d+)+)(?![\d.])", RegexOptions.Multiline)]
    private static partial Regex HeadingNumber();
    [GeneratedRegex(@"\b(?:code|fault|alarm|alarme|defaut) (\d{3,})\b")]
    private static partial Regex FaultCodeRequest();
    [GeneratedRegex(@"\b(?:title page|cover page|page de titre|page de garde)\b")]
    private static partial Regex TitlePageRequest();
    [GeneratedRegex(@"[\p{L}\p{N}]+(?:-[\p{L}\p{N}]+)*")]
    private static partial Regex IdToken();
    [GeneratedRegex(@"[\p{L}\p{N}]+")]
    private static partial Regex Word();
}
