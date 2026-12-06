using System.Diagnostics;
using System.Text.Encodings.Web;
using System.Text.Json;
using UglyToad.PdfPig;
using UglyToad.PdfPig.DocumentLayoutAnalysis.TextExtractor;

if (args.Length < 1)
{
    Console.Error.WriteLine("Usage: PdfNative file.pdf [repetitions]");
    return 2;
}

var repetitions = args.Length > 1 ? int.Parse(args[1]) : 1;
var jsonOptions = new JsonSerializerOptions { Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping };
Console.OutputEncoding = System.Text.Encoding.UTF8;

for (var iteration = 0; iteration < repetitions; iteration++)
{
    var timer = Stopwatch.StartNew();
    using var document = PdfDocument.Open(args[0]);
    var page = document.GetPage(1);
    var content = ContentOrderTextExtractor.GetText(page);
    Console.WriteLine(JsonSerializer.Serialize(new
    {
        iteration,
        elapsed_ms = timer.Elapsed.TotalMilliseconds,
        text = content,
        words = page.GetWords().Count(),
        tables = 0
    }, jsonOptions));
}

return 0;
