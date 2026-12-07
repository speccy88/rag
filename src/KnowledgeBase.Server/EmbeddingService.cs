using System.Diagnostics;
using System.Numerics;
using Microsoft.ML.OnnxRuntime;
using Microsoft.ML.OnnxRuntime.Tensors;
using TechnicalKnowledgeBase.Storage;
using Tokenizers.DotNet;

namespace TechnicalKnowledgeBase.Server;

internal interface IEmbeddingModel : IDisposable
{
    string Fingerprint { get; }
    IEnumerable<float[]> Encode(string text, bool query, CancellationToken cancellation);
}

internal sealed class XlmRobertaEmbedding : IEmbeddingModel
{
    private const int MaximumTokens = 512;
    private const int Dimensions = 384;
    private const int WindowOverlap = 64;
    private readonly Tokenizer tokenizer;
    private readonly InferenceSession session;
    private readonly bool e5;

    public XlmRobertaEmbedding(string model, string tokenizerFile, int threads, string fingerprint, bool e5)
    {
        Fingerprint = fingerprint;
        this.e5 = e5;
        tokenizer = new Tokenizer(vocabPath: tokenizerFile);
        try
        {
            using var settings = new Microsoft.ML.OnnxRuntime.SessionOptions
            {
                IntraOpNumThreads = threads,
                InterOpNumThreads = 1,
                ExecutionMode = ExecutionMode.ORT_SEQUENTIAL,
                GraphOptimizationLevel = GraphOptimizationLevel.ORT_ENABLE_ALL
            };
            settings.AppendExecutionProvider_CPU(1);
            session = new InferenceSession(model, settings);
        }
        catch { tokenizer.Dispose(); throw; }
    }

    public string Fingerprint { get; }

    public long[] Tokens(string text, bool query) => Tokenize(Prefix(query) + text);
    private string Prefix(bool query) => e5 ? (query ? "query: " : "passage: ") : "";
    private long[] Tokenize(string text) => tokenizer.Encode(text).Select(id => (long)id).ToArray();

    public IEnumerable<float[]> Encode(string text, bool query, CancellationToken cancellation)
    {
        var prefix = Prefix(query);
        var full = Tokenize(prefix + text);
        if (full.Length <= MaximumTokens)
        {
            yield return Infer(full, cancellation);
            yield break;
        }
        // XLM-R adds <s> and </s>. Each window gets its own passage/query prefix.
        var prefixIds = e5 ? Tokenize(prefix.TrimEnd())[..^1] : full[..1];
        if (!full.AsSpan(0, prefixIds.Length).SequenceEqual(prefixIds))
            throw new InvalidDataException("The tokenizer changed the window prefix contract.");
        var window = MaximumTokens - prefixIds.Length - 1;
        for (var start = prefixIds.Length; start < full.Length - 1; start += window - WindowOverlap)
        {
            var count = Math.Min(window, full.Length - 1 - start);
            var ids = new long[prefixIds.Length + count + 1];
            prefixIds.CopyTo(ids, 0);
            Array.Copy(full, start, ids, prefixIds.Length, count);
            ids[^1] = full[^1];
            yield return Infer(ids, cancellation);
            if (start + count == full.Length - 1) break;
        }
    }

    private float[] Infer(long[] ids, CancellationToken cancellation)
    {
        cancellation.ThrowIfCancellationRequested();
        var shape = new[] { 1, ids.Length };
        var inputs = new List<NamedOnnxValue>
        {
            NamedOnnxValue.CreateFromTensor("input_ids", new DenseTensor<long>(ids, shape)),
            NamedOnnxValue.CreateFromTensor("attention_mask",
                new DenseTensor<long>(Enumerable.Repeat(1L, ids.Length).ToArray(), shape))
        };
        if (session.InputMetadata.ContainsKey("token_type_ids"))
            inputs.Add(NamedOnnxValue.CreateFromTensor("token_type_ids", new DenseTensor<long>(shape)));
        using var runOptions = new RunOptions();
        using var registration = cancellation.Register(() => runOptions.Terminate = true);
        try
        {
            using var raw = session.Run(inputs, ["last_hidden_state"], runOptions);
            var output = raw[0].AsTensor<float>();
            if (output.Rank != 3 || output.Dimensions[1] != ids.Length || output.Dimensions[2] != Dimensions)
                throw new InvalidDataException("Unexpected encoder output dimensions.");
            var pooled = new float[Dimensions];
            var pooledTokens = e5 ? ids.Length : 1;
            for (var token = 0; token < pooledTokens; token++)
                for (var dimension = 0; dimension < Dimensions; dimension++)
                    pooled[dimension] += output[0, token, dimension];
            var norm = Math.Sqrt(pooled.Sum(value => (double)value * value));
            if (norm == 0 || !double.IsFinite(norm)) throw new InvalidDataException("Invalid vector norm.");
            for (var dimension = 0; dimension < Dimensions; dimension++)
                pooled[dimension] /= (float)norm;
            return pooled;
        }
        catch (OnnxRuntimeException) when (cancellation.IsCancellationRequested)
        { throw new OperationCanceledException(cancellation); }
    }

    public void Dispose() { session.Dispose(); tokenizer.Dispose(); }
}

internal sealed class EmbeddingService(
    KnowledgeStore store, ModelCatalog catalog, string modelId, int threads, bool background, ILogger<EmbeddingService> logger)
    : BackgroundService
{
    public const string DefaultModel = "granite-embedding-107m-multilingual";
    private readonly SemaphoreSlim wake = new(0, 1);
    private readonly SemaphoreSlim modelLock = new(1);
    private IEmbeddingModel? model;
    private string? failed;
    private int indexed;
    private int required;
    private int requested;
    private int completed;

    public object Status => new { model = modelId, installed = IsPresent, indexed, required, background, error = failed,
        pending = background && Volatile.Read(ref requested) != Volatile.Read(ref completed),
        provider = "CPUExecutionProvider", dimensions = 384 };
    public bool IsPresent => catalog.Find(modelId) is { } definition && catalog.IsPresent(definition);
    public string? Warning => failed ?? (!IsPresent ? "Embedding model unavailable." :
        indexed < required || Volatile.Read(ref requested) != Volatile.Read(ref completed)
            ? $"Vector index is incomplete ({indexed}/{required} anchors)." : null);
    public string? CurrentFingerprint => catalog.Find(modelId) is { } definition ? Fingerprint(definition) : null;
    public bool IsGranite => modelId == DefaultModel;
    public bool Accepts(string fingerprint) => catalog.List().Any(item =>
        item.Definition.Role == "embedding" && Fingerprint(item.Definition) == fingerprint);

    public void Schedule()
    {
        failed = null;
        Interlocked.Increment(ref requested);
        if (wake.CurrentCount == 0)
            try { wake.Release(); } catch (SemaphoreFullException) { }
    }

    private IEmbeddingModel GetModel()
    {
        if (model is not null) return model;
        var definition = catalog.Find(modelId) ?? throw new InvalidOperationException("Embedding model unavailable.");
        var weights = definition.Files.First(file => file.File == "model.onnx");
        var tokenizer = definition.Files.First(file => file.File == "tokenizer.json");
        var fingerprint = Fingerprint(definition);
        model = new XlmRobertaEmbedding(catalog.Open(definition, weights), catalog.Open(definition, tokenizer),
            threads, fingerprint, modelId == "multilingual-e5-small");
        return model;
    }

    public (SearchHit[] Hits, double EmbedMs, double VectorMs) Search(
        string query, SearchOptions options, CancellationToken cancellation)
    {
        if (!IsPresent || failed is not null) return ([], 0, 0);
        var watch = Stopwatch.StartNew();
        modelLock.Wait(cancellation);
        string fingerprint;
        float[][] queries;
        try
        {
            var active = GetModel();
            fingerprint = active.Fingerprint;
            queries = active.Encode(query, true, cancellation).ToArray();
        }
        catch (Exception error) when (error is not OperationCanceledException)
        {
            failed = "Embedding model could not run. BM25 is available.";
            logger.LogError(error, "Embedding runtime failure");
            return ([], 0, 0);
        }
        finally { modelLock.Release(); }
        var embeddingMs = watch.Elapsed.TotalMilliseconds;
        watch.Restart();
        var candidates = store.GetVectors(options, fingerprint, cancellation)
            .Where(item => item.Values.Length == 384)
            .GroupBy(item => item.Hit.AnchorId)
            .Select(windows =>
            {
                var bestScore = windows.Max(window => queries.Max(vector => Dot(vector, window.Values)));
                return windows.First().Hit with { Score = bestScore };
            })
            .OrderByDescending(hit => hit.Score).ThenBy(hit => hit.AnchorId, StringComparer.Ordinal)
            .Take(options.Limit).ToArray();
        return (candidates, embeddingMs, watch.Elapsed.TotalMilliseconds);
    }

    private static string Fingerprint(ModelDefinition definition) =>
        $"{definition.Id}/{definition.Revision}/{definition.Files.First(file => file.File == "model.onnx").Sha256}/" +
        $"{definition.Files.First(file => file.File == "tokenizer.json").Sha256}/384/" +
        (definition.Id == "multilingual-e5-small" ? "mean/l2/prefix" : "cls/l2/no-prefix") + "/window512-overlap64/v1";

    private static float Dot(ReadOnlySpan<float> first, ReadOnlySpan<float> second)
    {
        var lanes = Vector<float>.Count;
        var sum = Vector<float>.Zero;
        var index = 0;
        for (; index + lanes <= first.Length; index += lanes)
            sum += new Vector<float>(first.Slice(index, lanes)) * new Vector<float>(second.Slice(index, lanes));
        var result = Vector.Sum(sum);
        for (; index < first.Length; index++) result += first[index] * second[index];
        return result;
    }

    public object Diagnose(string text, bool query, CancellationToken cancellation)
    {
        modelLock.Wait(cancellation);
        try
        {
            var active = (XlmRobertaEmbedding)GetModel();
            return new { tokenIds = active.Tokens(text, query),
                vectors = active.Encode(text, query, cancellation).ToArray(), active.Fingerprint };
        }
        finally { modelLock.Release(); }
    }

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        if (!background) return;
        Schedule();
        while (!stoppingToken.IsCancellationRequested)
        {
            await wake.WaitAsync(stoppingToken);
            var generation = Volatile.Read(ref requested);
            try { if (IsPresent) await Index(stoppingToken); }
            catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested) { break; }
            catch (Exception error)
            {
                failed = "Some vectors could not be indexed. BM25 is available.";
                logger.LogWarning(error, "Embedding indexing failed");
            }
            finally { Volatile.Write(ref completed, generation); }
        }
    }

    private async Task Index(CancellationToken cancellation)
    {
        var options = new SearchOptions();
        var fingerprint = CurrentFingerprint ?? throw new InvalidOperationException("No configured embedding fingerprint.");
        var candidates = store.GetSemanticCandidates(options, cancellation);
        var ready = store.GetVectors(options, fingerprint, cancellation)
            .Select(item => item.Hit.AnchorId).ToHashSet(StringComparer.Ordinal);
        required = candidates.Count;
        indexed = candidates.Count(item => ready.Contains(item.Hit.AnchorId));
        foreach (var candidate in candidates.Where(item => item.Writable && !ready.Contains(item.Hit.AnchorId)))
        {
            await modelLock.WaitAsync(cancellation);
            try
            {
                if (!IsPresent) break;
                var vectors = GetModel().Encode(candidate.Text, false, cancellation).ToArray();
                store.SaveVectorBatch(candidate.Hit.AnchorId, fingerprint, vectors, expectedText: candidate.Text);
                indexed++;
            }
            finally { modelLock.Release(); }
            await Task.Delay(5, cancellation);
        }
    }

    public async Task Unload(CancellationToken cancellation)
    {
        await modelLock.WaitAsync(cancellation);
        try { model?.Dispose(); model = null; indexed = 0; }
        finally { modelLock.Release(); }
    }

    public override void Dispose()
    {
        base.Dispose();
        model?.Dispose();
    }
}
