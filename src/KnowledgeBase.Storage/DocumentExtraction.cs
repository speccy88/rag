using System.Diagnostics;
using System.Globalization;
using System.IO.Compression;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Xml;
using System.Xml.Linq;
using HtmlAgilityPack;
using PDFtoImage;
using SkiaSharp;
using UglyToad.PdfPig;
using UglyToad.PdfPig.DocumentLayoutAnalysis.TextExtractor;

namespace TechnicalKnowledgeBase.Storage;

internal sealed record EvidencePart(string Text, string Section = "", int? Page = null,
    string? PrintedPage = null, string? Cell = null, int Offset = 0, string? Bounds = null);
internal sealed record ExtractedDocument(IReadOnlyList<EvidencePart> Parts, string Status = "indexed", string? Message = null);

internal sealed partial class DocumentExtraction(StorageOptions options)
{
    public const string Fingerprint = "p6:pdfpig0.1.16/pdftoimage5.4.0;pdf-labels;ocr-tsv;opc-xml;hap1.13.1;paragraph-v1";

    public static IReadOnlyList<string> Extensions { get; } =
        [".txt", ".md", ".markdown", ".pdf", ".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff", ".docx", ".xlsx", ".csv", ".html", ".htm"];

    public ExtractedDocument Extract(string path, string? language, CancellationToken ct) => Path.GetExtension(path).ToLowerInvariant() switch
    {
        ".txt" => new(Plain(ReadText(path), false, ct)),
        ".md" or ".markdown" => new(Plain(ReadText(path), true, ct)),
        ".pdf" => Pdf(path, language, ct),
        ".png" or ".jpg" or ".jpeg" or ".bmp" or ".gif" or ".webp" or ".tif" or ".tiff" => Image(path, language, ct),
        ".docx" => new(Word(path, ct)),
        ".xlsx" => new(Workbook(path, ct)),
        ".csv" => new(Csv(path, ct)),
        ".html" or ".htm" => new(Html(path, ct)),
        _ => throw new NotSupportedException("Supported formats are TXT, Markdown, PDF, images, DOCX, XLSX, CSV and saved HTML.")
    };

    public string ProcessingFingerprint(string extension)
    {
        // OCR availability is part of the retry decision for partially indexed scans.
        var parser = extension is ".pdf" or ".png" or ".jpg" or ".jpeg" or ".bmp" or ".gif" or ".webp" or ".tif" or ".tiff"
            ? Fingerprint + ";ocr-paragraph-tsv-v3-stdin" : Fingerprint;
        var executable = ResolveTesseract();
        if (executable is null) return parser + ";ocr=absent";
        var dataDirectory = options.TesseractData ?? Path.Combine(Path.GetDirectoryName(executable)!, "tessdata");
        var version = FileVersionInfo.GetVersionInfo(executable).FileVersion;
        var languages = new[] { "eng", "fra" }.Select(code => new FileInfo(Path.Combine(dataDirectory, code + ".traineddata")))
            .Select(file => file.Exists ? $"{file.Length}/{file.LastWriteTimeUtc.Ticks}" : "missing");
        return $"{parser};ocr={version}/{File.GetLastWriteTimeUtc(executable).Ticks}/{string.Join(';', languages)}";
    }

    public static byte[] RenderPdf(string path, int page, string? bounds)
    {
        if (!OperatingSystem.IsWindows()) throw new PlatformNotSupportedException("The bundled PDF renderer targets Windows.");
        using var dimensions = File.OpenRead(path);
        var size = Conversion.GetPageSizes(dimensions, leaveOpen: true).ElementAt(page - 1);
        using var input = File.OpenRead(path);
        using var bitmap = Conversion.ToImage(input, page: page - 1, options: PdfRenderOptions(size.Width, size.Height, 144, 2640));
        return EncodePreview(bitmap, bounds);
    }

    public static byte[] RenderImage(string path, string? bounds)
    {
        using var codec = SKCodec.Create(path) ?? throw new InvalidDataException("Image decoder rejected the file.");
        if ((long)codec.Info.Width * codec.Info.Height > 16_000_000) throw new InvalidDataException("Image exceeds the 16 megapixel preview limit. Open the original to inspect it.");
        using var bitmap = SKBitmap.Decode(codec) ?? throw new InvalidDataException("Image decoder rejected the file.");
        return EncodePreview(bitmap, bounds);
    }

    private static byte[] EncodePreview(SKBitmap bitmap, string? bounds)
    {
        if (bounds is not null)
        {
            var overlay = JsonSerializer.Deserialize<SourceBounds>(bounds);
            if (overlay is not null && overlay.Width > 0 && overlay.Height > 0)
            {
                using var canvas = new SKCanvas(bitmap);
                using var paint = new SKPaint { Color = new SKColor(255, 193, 7, 90), IsAntialias = true };
                var sx = bitmap.Width / overlay.Width;
                var sy = bitmap.Height / overlay.Height;
                canvas.DrawRect((float)(overlay.Left * sx), (float)(overlay.Top * sy),
                    (float)(overlay.BoxWidth * sx), (float)(overlay.BoxHeight * sy), paint);
            }
        }
        using var png = bitmap.Encode(SKEncodedImageFormat.Png, 100);
        return png.ToArray();
    }

    private ExtractedDocument Pdf(string path, string? language, CancellationToken ct)
    {
        using var pdf = PdfDocument.Open(path);
        var navigation = new PdfNavigation(pdf);
        List<EvidencePart> parts = [];
        var omittedPages = new List<int>();
        var usedOcr = false;
        var extractorIssue = new HashSet<string>();
        for (var pageNumber = 1; pageNumber <= pdf.NumberOfPages; pageNumber++)
        {
            ct.ThrowIfCancellationRequested();
            try
            {
                var page = pdf.GetPage(pageNumber);
                var text = ContentOrderTextExtractor.GetText(page).Trim();
                var section = navigation.Section(pageNumber);
                var printed = navigation.PrintedLabel(pageNumber);
                if (text.Count(char.IsLetterOrDigit) >= 24)
                {
                    // PDF coordinates have a bottom-left origin. Expose page-level coordinates only
                    // for blocks that can be mapped back to the native letter stream.
                    var glyphs = page.Letters.Where(letter => !string.IsNullOrWhiteSpace(letter.Value)).ToArray();
                    var runs = Paragraphs(text, section, pageNumber, ct).Select(part => part with { PrintedPage = printed });
                    var searchOffset = 0;
                    var glyphText = string.Concat(glyphs.Select(glyph => glyph.Value));
                    foreach (var run in runs)
                    {
                        var needle = string.Concat(run.Text.Where(character => !char.IsWhiteSpace(character)));
                        var offset = glyphText.IndexOf(needle, searchOffset, StringComparison.Ordinal);
                        if (offset >= 0 && offset + needle.Length <= glyphs.Length && needle.Length > 0)
                        {
                            var matched = glyphs.AsSpan(offset, needle.Length).ToArray();
                            var left = matched.Min(letter => letter.BoundingBox.Left);
                            var right = matched.Max(letter => letter.BoundingBox.Right);
                            var bottom = matched.Min(letter => letter.BoundingBox.Bottom);
                            var top = matched.Max(letter => letter.BoundingBox.Top);
                            var bounds = new SourceBounds(page.Width, page.Height, left, page.Height - top, right - left, top - bottom);
                            parts.Add(run with { Bounds = JsonSerializer.Serialize(bounds) });
                            searchOffset = offset + needle.Length;
                        }
                        else parts.Add(run);
                    }
                    continue;
                }
                var executable = ResolveTesseract();
                if (executable is not null && OperatingSystem.IsWindows())
                {
                    var imagePath = Path.Combine(Path.GetTempPath(), $"tkb-ocr-{Guid.NewGuid():N}.png");
                    try
                    {
                        using var input = File.OpenRead(path);
                        Conversion.SavePng(imagePath, input, page: pageNumber - 1, options: PdfRenderOptions(page.Width, page.Height, 210, 3600));
                        var recognized = Ocr(executable, imagePath, language, pageNumber, ct);
                        if (recognized.Count > 0)
                        {
                            parts.AddRange(recognized.Select(part => part with { Section = section, PrintedPage = printed }));
                            usedOcr = true;
                            continue;
                        }
                    }
                    finally { File.Delete(imagePath); }
                }
                omittedPages.Add(pageNumber);
                if (!string.IsNullOrWhiteSpace(text)) parts.Add(new(text, section, pageNumber, printed));
            }
            catch (Exception e) when (e is not OperationCanceledException and not OutOfMemoryException)
            {
                omittedPages.Add(pageNumber);
                extractorIssue.Add(e.Message);
            }
        }
        var message = omittedPages.Count == 0 ? null : $"Missing recoverable text on physical pages {string.Join(", ", omittedPages.Take(30))}. " +
            (extractorIssue.Count == 0 ? "Check local OCR provisioning and source quality." : string.Join(" | ", extractorIssue.Take(3)));
        return new(parts, omittedPages.Count > 0 ? "partial" : usedOcr ? "ocr-indexed" : "indexed", message);
    }

    private ExtractedDocument Image(string path, string? language, CancellationToken ct)
    {
        var executable = ResolveTesseract();
        if (executable is null) return new([], "partial", "Tesseract OCR was not found. The original remains available for preview.");
        var parts = Ocr(executable, path, language, 1, ct);
        return parts.Count == 0 ? new(parts, "partial", "OCR found no text. Inspect the original image.") : new(parts, "ocr-indexed");
    }

    private List<EvidencePart> Ocr(string executable, string path, string? language, int page, CancellationToken ct)
    {
        using var process = new Process { StartInfo = new ProcessStartInfo(executable)
        {
            UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardInput = true,
            RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        } };
        var languageArg = language?.ToLowerInvariant() switch
        {
            "en" => "eng", "fr" => "fra", _ => "eng+fra"
        };
        foreach (var argument in new[] { "stdin", "stdout", "-l", languageArg, "--psm", "3" })
            process.StartInfo.ArgumentList.Add(argument);
        if (!string.IsNullOrWhiteSpace(options.TesseractData))
        {
            // Windows sets the child working directory as Unicode. Some Tesseract
            // Windows builds decode narrow command-line paths in the ANSI code page.
            process.StartInfo.WorkingDirectory = Path.GetFullPath(options.TesseractData);
            process.StartInfo.ArgumentList.Add("--tessdata-dir");
            process.StartInfo.ArgumentList.Add(".");
        }
        // The portable language pack has no tessdata/configs directory.
        process.StartInfo.ArgumentList.Add("-c");
        process.StartInfo.ArgumentList.Add("tessedit_create_tsv=1");
        process.StartInfo.Environment["OMP_THREAD_LIMIT"] = "2";
        process.Start();
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
        timeout.CancelAfter(TimeSpan.FromSeconds(120));
        var output = process.StandardOutput.ReadToEndAsync(timeout.Token);
        var errors = process.StandardError.ReadToEndAsync(timeout.Token);
        var input = SendOcrImage(process, path, timeout.Token);
        try { process.WaitForExitAsync(timeout.Token).GetAwaiter().GetResult(); }
        catch (OperationCanceledException)
        {
            if (!process.HasExited) process.Kill(entireProcessTree: true);
            ct.ThrowIfCancellationRequested();
            throw new TimeoutException("OCR exceeded the 120-second per-page deadline.");
        }
        try { input.GetAwaiter().GetResult(); }
        catch (IOException) when (process.ExitCode != 0) { /* Surface the decoder diagnostic below. */ }
        if (process.ExitCode != 0) throw new InvalidDataException("OCR failed: " + errors.GetAwaiter().GetResult().Trim());
        var rows = output.GetAwaiter().GetResult().Split('\n', StringSplitOptions.RemoveEmptyEntries)
            .Select(line => line.TrimEnd('\r').Split('\t', 12)).Where(row => row.Length == 12).ToList();
        var dimension = rows.FirstOrDefault(row => row[0] == "1");
        if (dimension is null)
            throw new InvalidDataException("OCR returned no TSV page record. " + errors.GetAwaiter().GetResult().Trim());
        var width = int.Parse(dimension[8], CultureInfo.InvariantCulture);
        var height = int.Parse(dimension[9], CultureInfo.InvariantCulture);
        var result = new List<EvidencePart>();
        var location = 0;
        var paragraphs = rows.Where(row => row[0] == "5" && !string.IsNullOrWhiteSpace(row[11]))
            .GroupBy(row => (Block: row[2], Paragraph: row[3]));
        foreach (var paragraph in paragraphs)
        foreach (var words in OcrPassages(paragraph))
        {
            var text = string.Join(' ', words.Select(row => row[11]));
            var left = words.Min(row => int.Parse(row[6], CultureInfo.InvariantCulture));
            var top = words.Min(row => int.Parse(row[7], CultureInfo.InvariantCulture));
            var right = words.Max(row => int.Parse(row[6], CultureInfo.InvariantCulture) + int.Parse(row[8], CultureInfo.InvariantCulture));
            var bottom = words.Max(row => int.Parse(row[7], CultureInfo.InvariantCulture) + int.Parse(row[9], CultureInfo.InvariantCulture));
            var bounds = JsonSerializer.Serialize(new SourceBounds(width, height, left, top, right - left, bottom - top));
            result.Add(new(text, $"Page {page}", page, Offset: location, Bounds: bounds));
            location += text.Length + 1;
        }
        return result;
    }

    private static async Task SendOcrImage(Process process, string path, CancellationToken ct)
    {
        await using var pipe = process.StandardInput.BaseStream;
        await using var input = File.OpenRead(path);
        await input.CopyToAsync(pipe, ct);
    }

    // Keep wrapped sentences and their operating conditions in one citable region.
    // Bound each region on detected word boundaries even on one very large OCR block.
    private static IEnumerable<List<string[]>> OcrPassages(IEnumerable<string[]> paragraph)
    {
        const int maxCharacters = 1800;
        var words = new List<string[]>();
        var length = 0;
        foreach (var word in paragraph)
        {
            if (words.Count > 0 && length + 1 + word[11].Length > maxCharacters)
            {
                yield return words;
                words = [];
                length = 0;
            }
            length += (words.Count > 0 ? 1 : 0) + word[11].Length;
            words.Add(word);
        }
        if (words.Count > 0) yield return words;
    }

    private string? ResolveTesseract()
    {
        string?[] candidates =
        [
            options.TesseractPath,
            Path.Combine(AppContext.BaseDirectory, "ocr", "tesseract.exe"),
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Tesseract-OCR", "tesseract.exe")
        ];
        return candidates.FirstOrDefault(File.Exists);
    }

    private static RenderOptions PdfRenderOptions(double width, double height, int preferredDpi, int maximumSide)
    {
        var longest = Math.Max(width, height);
        if (!double.IsFinite(longest) || longest < 1 || longest > maximumSide * 72d)
            throw new InvalidDataException("PDF page dimensions exceed the renderer limit.");
        var dpi = Math.Min(preferredDpi, (int)Math.Floor(maximumSide * 72d / longest));
        return new RenderOptions(Dpi: dpi, WithAnnotations: false, WithFormFill: false);
    }

    internal static string ReadText(string path)
    {
        using var stream = File.OpenRead(path);
        using var reader = new StreamReader(stream, new UTF8Encoding(false, true), detectEncodingFromByteOrderMarks: true);
        try { return reader.ReadToEnd(); }
        catch (DecoderFallbackException)
        {
            Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
            return File.ReadAllText(path, Encoding.GetEncoding(1252));
        }
    }

    private static IReadOnlyList<EvidencePart> Plain(string text, bool markdown, CancellationToken ct)
    {
        if (!markdown) return Paragraphs(text, "", null, ct).ToArray();
        var sections = new List<EvidencePart>();
        var headingStack = new string[6];
        var offset = 0;
        var pendingOffset = 0;
        var pending = new StringBuilder();
        foreach (var line in SplitLine().Split(text))
        {
            ct.ThrowIfCancellationRequested();
            var heading = MarkdownHeading().Match(line);
            if (heading.Success)
            {
                Flush();
                var depth = heading.Groups[1].Length - 1;
                headingStack[depth] = heading.Groups[2].Value.Trim();
                Array.Clear(headingStack, depth + 1, headingStack.Length - depth - 1);
            }
            else
            {
                if (pending.Length == 0) pendingOffset = offset;
                pending.AppendLine(line);
            }
            offset += line.Length + 1;
        }
        Flush();
        return sections;

        void Flush()
        {
            var section = string.Join(" / ", headingStack.Where(value => !string.IsNullOrWhiteSpace(value)));
            sections.AddRange(Paragraphs(pending.ToString(), section, null, ct).Select(part => part with { Offset = part.Offset + pendingOffset }));
            pending.Clear();
        }
    }

    internal static IEnumerable<EvidencePart> Paragraphs(string text, string section, int? page, CancellationToken ct)
    {
        var position = 0;
        foreach (var paragraph in BlankLine().Split(text))
        {
            ct.ThrowIfCancellationRequested();
            var offset = text.IndexOf(paragraph, position, StringComparison.Ordinal);
            if (offset < 0) offset = position;
            position = offset + paragraph.Length;
            var trimmed = paragraph.Trim();
            if (trimmed.Length == 0) continue;
            offset += paragraph.IndexOf(trimmed, StringComparison.Ordinal);
            const int size = 1800;
            for (var start = 0; start < trimmed.Length;)
            {
                var count = Math.Min(size, trimmed.Length - start);
                if (start + count < trimmed.Length)
                {
                    var end = trimmed.LastIndexOfAny(['\n', ' ', '\t'], start + count - 1, count / 2);
                    if (end > start) count = end - start;
                    else if (char.IsHighSurrogate(trimmed[start + count - 1])) count--;
                }
                var value = trimmed.Substring(start, count).Trim();
                if (value.Length > 0) yield return new(value, section, page, Offset: offset + start);
                start += count;
            }
        }
    }

    private static List<EvidencePart> Html(string path, CancellationToken ct)
    {
        var document = new HtmlDocument();
        document.LoadHtml(ReadText(path));
        foreach (var unwanted in document.DocumentNode.SelectNodes("//script|//style|//iframe|//object|//template")?.ToArray() ?? [])
            unwanted.Remove();
        var nodes = document.DocumentNode.SelectNodes("//body//*[self::h1 or self::h2 or self::h3 or self::h4 or self::h5 or self::h6 or self::p or self::tr or self::li or self::pre]");
        if (nodes is null) return Paragraphs(HtmlEntity.DeEntitize(document.DocumentNode.InnerText), "", null, ct).ToList();
        var results = new List<EvidencePart>();
        var headings = new string[6];
        foreach (var node in nodes)
        {
            ct.ThrowIfCancellationRequested();
            if (node.Ancestors().Any(parent => parent.Name == "tr" || parent.Name == "li")) continue;
            var value = HtmlEntity.DeEntitize(node.InnerText).Trim();
            var section = string.Join(" / ", headings.Where(heading => !string.IsNullOrWhiteSpace(heading)));
            if (node.Name is "h1" or "h2" or "h3" or "h4" or "h5" or "h6")
            {
                var level = node.Name[1] - '1';
                headings[level] = value;
                Array.Clear(headings, level + 1, headings.Length - level - 1);
            }
            else if (node.Name == "tr")
            {
                var cells = node.Elements("td").Concat(node.Elements("th")).OrderBy(cell => cell.StreamPosition).ToArray();
                var header = node.Ancestors("table").FirstOrDefault()?.SelectSingleNode(".//tr[th]")?.Elements("th")
                    .Select(cell => HtmlEntity.DeEntitize(cell.InnerText).Trim()).ToArray() ?? [];
                value = string.Join(" | ", cells.Select((cell, i) => (cell.Name == "td" && i < header.Length ? header[i] + ": " : "") + HtmlEntity.DeEntitize(cell.InnerText).Trim()));
                if (value.Length > 0) results.Add(new(value, section, Offset: node.StreamPosition));
            }
            else if (value.Length > 0) results.Add(new(value, section, Offset: node.StreamPosition));
        }
        return results;
    }

    private static List<EvidencePart> Word(string path, CancellationToken ct)
    {
        using var archive = ZipFile.OpenRead(path);
        var xml = ReadXml(archive, "word/document.xml");
        XNamespace w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
        var result = new List<EvidencePart>();
        var headings = new string[9];
        var offset = 0;
        var page = 1;
        foreach (var node in xml.Root?.Element(w + "body")?.Elements() ?? [])
        {
            ct.ThrowIfCancellationRequested();
            var section = string.Join(" / ", headings.Where(value => !string.IsNullOrWhiteSpace(value)));
            if (node.Name == w + "tbl")
            {
                var rows = node.Elements(w + "tr").Select(row => row.Elements(w + "tc").Select(Text).ToArray()).ToArray();
                for (var row = 0; row < rows.Length; row++)
                {
                    var value = string.Join(" | ", rows[row].Select((cell, col) => (row > 0 && col < rows[0].Length ? rows[0][col] + ": " : "") + cell));
                    result.Add(new(value, section, page, Offset: offset++));
                }
                continue;
            }
            if (node.Name != w + "p") continue;
            var paragraph = Text(node);
            var style = (string?)node.Element(w + "pPr")?.Element(w + "pStyle")?.Attribute(w + "val");
            if (style is not null && style.StartsWith("Heading", StringComparison.OrdinalIgnoreCase) && int.TryParse(style.AsSpan(7), out var level) && level is >= 1 and <= 9)
            {
                headings[level - 1] = paragraph;
                Array.Clear(headings, level, headings.Length - level);
            }
            else if (paragraph.Length > 0) result.Add(new(paragraph, section, page, Offset: offset++));
            page += node.Descendants(w + "br").Count(value => (string?)value.Attribute(w + "type") == "page");
        }
        if (archive.GetEntry("word/footnotes.xml") is not null)
            foreach (var footnote in ReadXml(archive, "word/footnotes.xml").Descendants(w + "footnote"))
            {
                var value = Text(footnote);
                if (value.Length > 0) result.Add(new(value, "Footnotes", Offset: offset++));
            }
        return result;

        string Text(XElement element) => string.Concat(element.Descendants(w + "t").Select(text => text.Value)).Trim();
    }

    private static List<EvidencePart> Workbook(string path, CancellationToken ct)
    {
        using var archive = ZipFile.OpenRead(path);
        var workbook = ReadXml(archive, "xl/workbook.xml");
        XNamespace main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";
        XNamespace rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
        var relations = ReadXml(archive, "xl/_rels/workbook.xml.rels").Root!.Elements()
            .Where(item => item.Attribute("TargetMode")?.Value != "External")
            .ToDictionary(item => item.Attribute("Id")!.Value, item => item.Attribute("Target")!.Value, StringComparer.Ordinal);
        var shared = archive.GetEntry("xl/sharedStrings.xml") is null ? [] :
            ReadXml(archive, "xl/sharedStrings.xml").Descendants(main + "si").Select(StringValue).ToArray();
        var parts = new List<EvidencePart>();
        foreach (var sheet in workbook.Descendants(main + "sheet"))
        {
            ct.ThrowIfCancellationRequested();
            var name = sheet.Attribute("name")!.Value;
            var target = relations[sheet.Attribute(rel + "id")!.Value];
            var entry = target.StartsWith('/') ? target.TrimStart('/') : "xl/" + target;
            if (!entry.StartsWith("xl/worksheets/", StringComparison.Ordinal) || entry.Contains("..", StringComparison.Ordinal)) continue;
            var xml = ReadXml(archive, entry);
            var rows = xml.Descendants(main + "row").Select(row => row.Elements(main + "c")
                .Select(cell => (Address: cell.Attribute("r")?.Value ?? "", Text: CellValue(cell)))
                .Where(cell => cell.Address.Length > 0 && cell.Text.Length > 0).ToArray()).Where(row => row.Length > 0).ToArray();
            if (rows.Length == 0) continue;
            var cellValues = rows.SelectMany(row => row).ToDictionary(cell => cell.Address, cell => cell.Text, StringComparer.OrdinalIgnoreCase);
            var merges = xml.Descendants(main + "mergeCell").Select(cell => cell.Attribute("ref")?.Value ?? "").ToArray();
            var headers = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            var headerRow = 0;
            // Use a later, wider row after a merged title row as the column header row.
            for (var rowIndex = 0; rowIndex < Math.Min(4, rows.Length); rowIndex++)
            {
                if (rows[rowIndex].Length >= 2)
                {
                    headerRow = rowIndex;
                    break;
                }
            }
            var mergedHeading = string.Join(" | ", merges.Select(range => (Range: range, Start: range.Split(':')[0]))
                .Where(merge => cellValues.ContainsKey(merge.Start))
                .Select(merge => $"{merge.Range}: {cellValues[merge.Start]}"));
            foreach (var header in rows[headerRow]) headers[Column(header.Address)] = header.Text;
            foreach (var (row, index) in rows.Select((value, index) => (value, index)))
            {
                ct.ThrowIfCancellationRequested();
                var rowText = string.Join(" | ", row.Select(cell => $"{cell.Address} " +
                    (index > headerRow && headers.TryGetValue(Column(cell.Address), out var header) ? header + ": " : "") + cell.Text));
                if (mergedHeading.Length > 0) rowText = "Merged cells: " + mergedHeading + " | " + rowText;
                var location = row.Length == 1 ? row[0].Address : row[0].Address + ":" + row[^1].Address;
                parts.Add(new(rowText, name, Cell: $"{name}!{location}", Offset: index));
            }
        }
        return parts;

        string StringValue(XElement value) => string.Concat(value.Descendants(main + "t").Select(text => text.Value));
        string CellValue(XElement cell)
        {
            var raw = cell.Element(main + "v")?.Value ?? "";
            var formula = cell.Element(main + "f")?.Value;
            if (formula is not null) return "=" + formula + (raw.Length > 0 ? $" [cached: {raw}]" : " [no cached value]");
            return cell.Attribute("t")?.Value switch
            {
                "s" when int.TryParse(raw, out var index) && index >= 0 && index < shared.Length => shared[index],
                "inlineStr" => StringValue(cell),
                _ => raw
            };
        }
    }

    private static List<EvidencePart> Csv(string path, CancellationToken ct)
    {
        var text = ReadText(path);
        var preview = text.Split('\n', 2)[0];
        var delimiter = UnquotedCount(preview, ';') >= UnquotedCount(preview, ',') && UnquotedCount(preview, ';') > 0 ? ';' : ',';
        using var reader = new StringReader(text);
        using var parser = new Microsoft.VisualBasic.FileIO.TextFieldParser(reader)
        {
            HasFieldsEnclosedInQuotes = true, TrimWhiteSpace = false
        };
        parser.SetDelimiters(delimiter.ToString());
        var headers = parser.ReadFields() ?? [];
        var result = new List<EvidencePart>();
        var rowNumber = 1;
        while (!parser.EndOfData)
        {
            ct.ThrowIfCancellationRequested();
            var fields = parser.ReadFields() ?? [];
            rowNumber++;
            var cell = $"CSV!A{rowNumber}:{ColumnLetter(fields.Length)}{rowNumber}";
            var value = string.Join(" | ", fields.Select((field, index) => (index < headers.Length ? headers[index] + ": " : "") + field));
            if (value.Length > 0) result.Add(new(value, "CSV", Cell: cell, Offset: rowNumber));
        }
        return result;
    }

    private static int UnquotedCount(string text, char delimiter)
    {
        var quoted = false;
        var count = 0;
        foreach (var value in text)
        {
            if (value == '"') quoted = !quoted;
            if (value == delimiter && !quoted) count++;
        }
        return count;
    }

    private static string Column(string address) => new(address.TakeWhile(char.IsAsciiLetter).ToArray());

    private static string ColumnLetter(int count)
    {
        var name = "";
        for (var index = count; index > 0; index = (index - 1) / 26) name = (char)('A' + (index - 1) % 26) + name;
        return name;
    }

    private static XDocument ReadXml(ZipArchive archive, string entryName)
    {
        var entry = archive.GetEntry(entryName) ?? throw new InvalidDataException($"Missing Office component {entryName}.");
        if (entry.Length > 128L * 1024 * 1024) throw new InvalidDataException($"Office component {entryName} exceeds the extraction bound.");
        using var stream = entry.Open();
        using var reader = XmlReader.Create(stream, new XmlReaderSettings
        {
            DtdProcessing = DtdProcessing.Prohibit, XmlResolver = null, MaxCharactersInDocument = 128L * 1024 * 1024
        });
        return XDocument.Load(reader, LoadOptions.PreserveWhitespace);
    }

    private sealed record SourceBounds(double Width, double Height, double Left, double Top, double BoxWidth, double BoxHeight);

    [GeneratedRegex(@"\r?\n")]
    private static partial Regex SplitLine();

    [GeneratedRegex(@"(?:\r?\n[\t ]*){2,}")]
    private static partial Regex BlankLine();

    [GeneratedRegex(@"^(#{1,6})[\t ]+(.+?)\s*#*\s*$")]
    private static partial Regex MarkdownHeading();
}
