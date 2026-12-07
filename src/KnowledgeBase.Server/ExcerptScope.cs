using System.Text.RegularExpressions;
using TechnicalKnowledgeBase.Storage;

namespace TechnicalKnowledgeBase.Server;

// Only applies while assembling deterministic answers. Never hides a search result.
internal sealed partial class ExcerptScope
{
    private enum Kind { Equipment, Model, Fault }
    private readonly record struct Id(Kind Kind, string Value);
    private readonly HashSet<Id> requested;

    public ExcerptScope(string question) => requested = ReadIds(question);

    public Func<string, bool> ForSource(SearchHit source)
    {
        if (requested.Count == 0) return static _ => true;
        var metadata = ReadIds(source.Equipment + " " + source.Title + " " + source.Section);
        var paragraph = ReadIds(source.Text);
        var requestedKinds = requested.Select(id => id.Kind).Distinct().ToArray();
        return sentence =>
        {
            var explicitIds = ReadIds(sentence);
            var supported = false;
            foreach (var kind in requestedKinds)
            {
                // A sentence can identify its own subject inside a multi-asset manual.
                // An unnamed instruction inherits only unambiguous source context.
                var scope = explicitIds.Any(id => id.Kind == kind) ? explicitIds :
                    metadata.Any(id => id.Kind == kind) ? metadata : paragraph;
                foreach (var id in scope.Where(id => id.Kind == kind))
                {
                    if (!requested.Contains(id)) return false;
                    supported = true;
                }
            }
            return supported;
        };
    }

    private static HashSet<Id> ReadIds(string value)
    {
        var normalized = value.ToUpperInvariant().Replace('\u2010', '-').Replace('\u2011', '-').Replace('\u2212', '-');
        var result = new HashSet<Id>();
        foreach (Match match in Tag().Matches(normalized))
        {
            var token = match.Value;
            if (token.Count(char.IsDigit) < 2) continue;
            var firstSeparator = token.IndexOf('-');
            var kind = firstSeparator > 0 && token[..firstSeparator].All(char.IsLetter) ? Kind.Equipment :
                token[0] is 'E' or 'F' && char.IsDigit(token[1]) ? Kind.Fault : Kind.Model;
            result.Add(new(kind, token));
        }
        foreach (Match match in NumericFault().Matches(normalized))
            result.Add(new(Kind.Fault, match.Groups[1].Value));
        return result;
    }

    [GeneratedRegex(@"(?<![\p{L}\p{N}_-])[A-Z]{1,12}(?:-[A-Z0-9]+|[0-9][A-Z0-9]*)(?:-[A-Z0-9]+)*(?![\p{L}\p{N}_-])")]
    private static partial Regex Tag();
    [GeneratedRegex(@"\b(?:ALARM|ALARME|FAULT|D[ÉE]FAUT|CODE)\s+(?:CODE\s+)?[:#]?\s*([0-9]{3,})(?![\p{L}\p{N}]|[.,][0-9])")]
    private static partial Regex NumericFault();
}
