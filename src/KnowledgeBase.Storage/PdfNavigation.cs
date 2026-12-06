using UglyToad.PdfPig;
using UglyToad.PdfPig.Outline;
using UglyToad.PdfPig.Tokens;

namespace TechnicalKnowledgeBase.Storage;

internal sealed class PdfNavigation(PdfDocument document)
{
    private readonly (int Page, string Path)[] sections = ReadSections(document);
    private readonly LabelRange[] ranges = ReadLabels(document);

    public string Section(int page) => sections.LastOrDefault(section => section.Page <= page).Path ?? $"Page {page}";

    public string? PrintedLabel(int page)
    {
        var range = ranges.LastOrDefault(range => range.Start < page);
        if (range is null) return null;
        var value = page - 1L - range.Start + range.First;
        if (value is < 1 or > 100_000) return null;
        return range.Prefix + (range.Style switch
        {
            "D" => value.ToString(System.Globalization.CultureInfo.InvariantCulture),
            "R" when value <= 3999 => Roman((int)value),
            "r" when value <= 3999 => Roman((int)value).ToLowerInvariant(),
            "A" when value <= 2600 => Alphabetic((int)value),
            "a" when value <= 2600 => Alphabetic((int)value).ToLowerInvariant(),
            _ => ""
        });
    }

    private static (int Page, string Path)[] ReadSections(PdfDocument document)
    {
        var sections = new List<(int, string)>();
        try
        {
            if (document.TryGetBookmarks(out var bookmarks))
                Visit(bookmarks.Roots, "", 0);
        }
        catch (Exception e) when (e is not OutOfMemoryException) { }
        return sections.OrderBy(section => section.Item1).ToArray();

        void Visit(IReadOnlyList<BookmarkNode> nodes, string prefix, int depth)
        {
            if (depth == 32 || sections.Count >= 10_000) return;
            foreach (var node in nodes)
            {
                var title = node.Title.Trim();
                var path = prefix.Length == 0 ? title : prefix + " / " + title;
                if (node is DocumentBookmarkNode local && local.PageNumber > 0 && local.PageNumber <= document.NumberOfPages && path.Length > 0)
                    sections.Add((local.PageNumber, path));
                Visit(node.Children, path, depth + 1);
            }
        }
    }

    private static LabelRange[] ReadLabels(PdfDocument document)
    {
        var entries = new List<LabelRange>();
        var structure = document.Structure;
        var visited = new HashSet<IToken>();
        try
        {
            Visit(Value(structure.Catalog.CatalogDictionary, "PageLabels"), 0);
        }
        catch (Exception e) when (e is not OutOfMemoryException) { }
        return entries.OrderBy(entry => entry.Start).ToArray();

        void Visit(IToken? token, int depth)
        {
            if (token is null || depth == 32 || entries.Count >= 10_000 || !visited.Add(token)) return;
            if (Dereference(token) is not DictionaryToken node) return;
            if (Dereference(Value(node, "Nums")) is ArrayToken numbers)
                for (var i = 0; i + 1 < numbers.Data.Count && entries.Count < 10_000; i += 2)
                {
                    if (numbers.Data[i] is not NumericToken start || start.Data < 0 || start.Data >= document.NumberOfPages ||
                        Dereference(numbers.Data[i + 1]) is not DictionaryToken label) continue;
                    var first = Dereference(Value(label, "St")) is NumericToken firstNumber && firstNumber.Data is >= 1 and <= 100_000
                        ? (int)firstNumber.Data : 1;
                    var style = (Dereference(Value(label, "S")) as NameToken)?.Data;
                    var prefix = Dereference(Value(label, "P")) switch
                    {
                        StringToken value => value.Data,
                        HexToken value => value.Data,
                        _ => ""
                    };
                    entries.Add(new((int)start.Data, first, style, prefix));
                }
            if (Dereference(Value(node, "Kids")) is ArrayToken children)
                foreach (var child in children.Data) Visit(child, depth + 1);
        }

        IToken? Value(DictionaryToken dictionary, string key) => dictionary.Data.TryGetValue(key, out var token) ? token : null;

        IToken? Dereference(IToken? token) => token is IndirectReferenceToken reference ? structure.GetObject(reference.Data).Data : token;
    }

    private static string Alphabetic(int value) => new((char)('A' + (value - 1) % 26), (value - 1) / 26 + 1);

    private static string Roman(int value)
    {
        var result = new System.Text.StringBuilder();
        (int, string)[] pairs = [(1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"),
            (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")];
        foreach (var (number, symbol) in pairs)
            while (value >= number)
            {
                result.Append(symbol);
                value -= number;
            }
        return result.ToString();
    }

    private sealed record LabelRange(int Start, int First, string? Style, string Prefix);
}
