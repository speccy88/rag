using System.Collections.Concurrent;
using System.Net;
using System.Net.Http.Headers;
using System.Security.Cryptography;
using System.Text.Json;

namespace TechnicalKnowledgeBase.Server;

internal sealed class ModelCatalog(string root, string manifest) : IDisposable
{
    private readonly ModelDefinition[] definitions = File.Exists(manifest)
        ? JsonSerializer.Deserialize<ModelDefinition[]>(File.ReadAllText(manifest), new JsonSerializerOptions(JsonSerializerDefaults.Web)) ?? []
        : [];
    private readonly HttpClient downloads = new() { Timeout = Timeout.InfiniteTimeSpan };
    private readonly SemaphoreSlim transfer = new(1);
    private readonly ConcurrentDictionary<string, (long Bytes, long Timestamp, string Hash)> verified = new();

    public ModelStatus[] List() => definitions.Select(model =>
    {
        var installed = model.Files.Where(file => HasLength(PathFor(model, file), file.Bytes)).Sum(file => file.Bytes);
        var partial = model.Files.Sum(file => Size(PathFor(model, file) + ".part"));
        return new ModelStatus(model, installed == model.Files.Sum(file => file.Bytes) ? "installed" :
            partial > 0 ? "partial" : "absent", installed, partial);
    }).ToArray();

    public ModelDefinition? Find(string id) => definitions.FirstOrDefault(model => model.Id == id);

    public bool IsPresent(ModelDefinition model) =>
        model.Files.All(file => HasLength(PathFor(model, file), file.Bytes));

    public string Open(ModelDefinition model, ModelArtifact file)
    {
        var path = PathFor(model, file);
        using var stream = File.OpenRead(path);
        var timestamp = File.GetLastWriteTimeUtc(path).Ticks;
        if (stream.Length != file.Bytes)
            throw new InvalidDataException($"Unexpected length for {file.File}.");
        if (verified.TryGetValue(path, out var prior) && prior == (file.Bytes, timestamp, file.Sha256))
            return path;
        var hash = Convert.ToHexString(SHA256.HashData(stream));
        if (!hash.Equals(file.Sha256, StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException($"SHA-256 verification failed for {file.File}.");
        verified[path] = (file.Bytes, timestamp, file.Sha256);
        return path;
    }

    public async Task Download(string id, CancellationToken cancellation)
    {
        var model = Find(id) ?? throw new ArgumentException("Unknown model.");
        if (!await transfer.WaitAsync(0, cancellation))
            throw new InvalidOperationException("Another model transfer is active.");
        try
        {
            foreach (var file in model.Files)
            {
                cancellation.ThrowIfCancellationRequested();
                var path = PathFor(model, file);
                if (File.Exists(path))
                {
                    try { Open(model, file); continue; }
                    catch (InvalidDataException) { }
                }
                if (!Uri.TryCreate(file.Url, UriKind.Absolute, out var uri) || uri.Scheme != "https")
                    throw new ArgumentException("The model has no trusted download URL.");
                Directory.CreateDirectory(Path.GetDirectoryName(path)!);
                var partial = path + ".part";
                var offset = Size(partial);
                if (offset > file.Bytes) { File.Delete(partial); offset = 0; }
                if (offset < file.Bytes)
                    await DownloadFile(uri, partial, offset, file.Bytes, cancellation);
                using (var stream = File.OpenRead(partial))
                {
                    var hash = Convert.ToHexString(await SHA256.HashDataAsync(stream, cancellation));
                    if (stream.Length != file.Bytes || !hash.Equals(file.Sha256, StringComparison.OrdinalIgnoreCase))
                    {
                        stream.Close();
                        File.Delete(partial);
                        throw new InvalidOperationException($"SHA-256 verification failed for {file.File}.");
                    }
                }
                File.Move(partial, path, true);
            }
        }
        finally { transfer.Release(); }
    }

    private async Task DownloadFile(Uri uri, string partial, long offset, long expected, CancellationToken cancellation)
    {
        using var request = new HttpRequestMessage(HttpMethod.Get, uri);
        if (offset > 0) request.Headers.Range = new RangeHeaderValue(offset, null);
        using var response = await downloads.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellation);
        response.EnsureSuccessStatusCode();
        var append = response.StatusCode == HttpStatusCode.PartialContent;
        if (append && response.Content.Headers.ContentRange?.From != offset)
            throw new InvalidOperationException("Server returned an unexpected byte range.");
        await using var source = await response.Content.ReadAsStreamAsync(cancellation);
        await using var output = new FileStream(partial, append ? FileMode.Append : FileMode.Create,
            FileAccess.Write, FileShare.Read, 131072, FileOptions.Asynchronous);
        var buffer = new byte[131072];
        int count;
        while ((count = await source.ReadAsync(buffer, cancellation)) != 0)
        {
            if (output.Position + count > expected)
                throw new InvalidOperationException("Model transfer exceeded the declared size.");
            await output.WriteAsync(buffer.AsMemory(0, count), cancellation);
        }
    }

    public void Remove(string id)
    {
        var model = Find(id) ?? throw new ArgumentException("Unknown model.");
        if (!transfer.Wait(0)) throw new InvalidOperationException("A model transfer is active.");
        try
        {
            foreach (var file in model.Files)
            {
                var path = PathFor(model, file);
                verified.TryRemove(path, out _);
                File.Delete(path);
                File.Delete(path + ".part");
            }
        }
        finally { transfer.Release(); }
    }

    private string PathFor(ModelDefinition model, ModelArtifact file)
    {
        if (Path.GetFileName(model.Id) != model.Id || Path.GetFileName(file.File) != file.File)
            throw new ArgumentException("Invalid model inventory entry.");
        return Path.Combine(root, model.Id, file.File);
    }

    private static long Size(string path) => File.Exists(path) ? new FileInfo(path).Length : 0;
    private static bool HasLength(string path, long length) => File.Exists(path) && Size(path) == length;
    public void Dispose() { downloads.Dispose(); transfer.Dispose(); }
}
