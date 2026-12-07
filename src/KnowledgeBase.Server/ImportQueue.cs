using System.Collections.Concurrent;
using System.Threading.Channels;
using TechnicalKnowledgeBase.Storage;

namespace TechnicalKnowledgeBase.Server;

internal sealed record ImportProgress(string Id, string Status, int Completed, int Total,
    string Message, IReadOnlyList<ImportResult> Files);

internal sealed class ImportQueue(KnowledgeStore store, EmbeddingService embeddings, ILogger<ImportQueue> logger)
    : BackgroundService
{
    private sealed record Entry(ImportBatch Batch, CancellationTokenSource Cancellation, DateTimeOffset Created)
    {
        public volatile ImportProgress Progress = null!;
    }
    private static readonly HashSet<string> Extensions = new(StringComparer.OrdinalIgnoreCase)
    { ".txt", ".md", ".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".docx", ".xlsx", ".csv", ".html", ".htm" };
    private readonly Channel<Entry> queue = Channel.CreateBounded<Entry>(new BoundedChannelOptions(8) { SingleReader = true });
    private readonly ConcurrentDictionary<string, Entry> jobs = new();

    public ImportProgress? Enqueue(ImportBatch batch)
    {
        if (batch.Paths is null || batch.Paths.Length is < 1 or > 250 ||
            batch.Paths.Any(path => !Path.IsPathFullyQualified(path)))
            throw new ArgumentException("Supply 1–250 absolute paths.");
        var id = Guid.NewGuid().ToString("N");
        var entry = new Entry(batch, new CancellationTokenSource(), DateTimeOffset.UtcNow)
        { Progress = new(id, "queued", 0, batch.Paths.Length, "", []) };
        if (!jobs.TryAdd(id, entry) || !queue.Writer.TryWrite(entry))
        {
            jobs.TryRemove(id, out _);
            entry.Cancellation.Dispose();
            return null;
        }
        foreach (var old in jobs.Where(item => item.Value.Progress.Status is "completed" or "cancelled" or "failed")
                     .OrderByDescending(item => item.Value.Created).Skip(80))
            if (jobs.TryRemove(old.Key, out var removed)) removed.Cancellation.Dispose();
        return entry.Progress;
    }

    public ImportProgress? Get(string id) => jobs.TryGetValue(id, out var job) ? job.Progress : null;

    public bool Cancel(string id)
    {
        if (!jobs.TryGetValue(id, out var job) || job.Progress.Status is "completed" or "cancelled" or "failed") return false;
        job.Cancellation.Cancel();
        return true;
    }

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        await foreach (var job in queue.Reader.ReadAllAsync(stoppingToken))
        {
            using var execution = CancellationTokenSource.CreateLinkedTokenSource(stoppingToken, job.Cancellation.Token);
            execution.CancelAfter(TimeSpan.FromMinutes(30));
            var token = execution.Token;
            var progress = job.Progress;
            var results = new List<ImportResult>();
            try
            {
                var files = Expand(job.Batch, token).Distinct(StringComparer.OrdinalIgnoreCase).Take(5001).ToArray();
                if (files.Length > 5000) throw new ArgumentException("Folder import exceeds 5,000 files.");
                progress = progress with { Status = "running", Total = files.Length };
                Persist(job, progress);
                foreach (var file in files)
                {
                    token.ThrowIfCancellationRequested();
                    try { results.Add(store.Import(file, job.Batch.Options ?? new(), token)); }
                    catch (Exception error) when (error is not OperationCanceledException)
                    {
                        logger.LogWarning(error, "Document import failed for {Filename}", Path.GetFileName(file));
                        results.Add(new("", "", Path.GetFileName(file), "", "failed", 0, error.Message));
                    }
                    job.Progress = progress with { Completed = results.Count, Files = results.ToArray() };
                }
                if (results.Count > 0) embeddings.Schedule();
                Persist(job, job.Progress with { Status = "completed" });
            }
            catch (OperationCanceledException) { Persist(job, job.Progress with { Status = "cancelled" }); }
            catch (Exception error)
            {
                logger.LogError(error, "Import job failed");
                Persist(job, job.Progress with { Status = "failed", Message = error.Message });
            }
            finally { if (results.Count > 0 && job.Progress.Status != "completed") embeddings.Schedule(); }
        }
    }

    private void Persist(Entry job, ImportProgress progress)
    {
        job.Progress = progress;
        try
        {
            store.SaveJob(new(progress.Id, "import", progress.Status, progress.Message,
                job.Created.ToString("O"), DateTimeOffset.UtcNow.ToString("O")));
        }
        catch (Exception error) { logger.LogWarning(error, "Unable to persist job status"); }
    }

    private static IEnumerable<string> Expand(ImportBatch batch, CancellationToken cancellation)
    {
        foreach (var path in batch.Paths)
        {
            cancellation.ThrowIfCancellationRequested();
            if (!Directory.Exists(path))
            {
                yield return path;
                continue;
            }
            if (!batch.ApprovedFolders) throw new ArgumentException("Folder import requires explicit approval.");
            var options = new EnumerationOptions
            {
                RecurseSubdirectories = true, MaxRecursionDepth = 16,
                AttributesToSkip = FileAttributes.ReparsePoint, IgnoreInaccessible = false
            };
            foreach (var file in Directory.EnumerateFiles(path, "*", options))
                if (Extensions.Contains(Path.GetExtension(file))) yield return file;
        }
    }
}
