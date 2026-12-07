using System.Diagnostics;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Microsoft.AspNetCore.Hosting.Server;
using Microsoft.AspNetCore.Hosting.Server.Features;
using TechnicalKnowledgeBase.Server;
using TechnicalKnowledgeBase.Storage;

var builder = WebApplication.CreateSlimBuilder(args);
var config = builder.Configuration;
var json = new JsonSerializerOptions(JsonSerializerDefaults.Web);
var root = Path.GetFullPath(config["root"] ?? throw new ArgumentException("Supply --root <local KB directory>."));
var appRoot = Path.GetFullPath(config["app-root"] ?? AppContext.BaseDirectory);
var modelRoot = Path.GetFullPath(config["models"] ?? Path.Combine(appRoot, "models"));
var threads = Math.Clamp(config.GetValue("threads", 2), 1, Math.Max(1, Environment.ProcessorCount));
var parentPid = config.GetValue("parent", 0);
var localToken = Environment.GetEnvironmentVariable("TKB_LOCAL_TOKEN");
Environment.SetEnvironmentVariable("TKB_LOCAL_TOKEN", null);
var lan = config["lan-profile"] is { Length: > 0 } lanPath
    ? JsonSerializer.Deserialize<LanProfile>(File.ReadAllText(lanPath), json) ?? throw new ArgumentException("Empty LAN profile.")
    : null;
if (lan is null && (string.IsNullOrWhiteSpace(localToken) || localToken.Length < 32))
    throw new ArgumentException("Set a random TKB_LOCAL_TOKEN of at least 32 characters.");
if (lan is not null && (lan.Port is < 1024 or > 65535 || lan.Identities.Length == 0 ||
    lan.Identities.Any(i => i.TokenSha256.Length != 64 || !i.TokenSha256.All(Uri.IsHexDigit))))
    throw new ArgumentException("Invalid LAN port or identity configuration.");

builder.WebHost.ConfigureKestrel(server =>
{
    server.AddServerHeader = false;
    server.Limits.MaxRequestBodySize = 1_048_576;
    if (lan is null)
        server.Listen(IPAddress.Loopback, config.GetValue("port", 0));
    else
        server.ListenAnyIP(lan.Port, endpoint => endpoint.UseHttps(lan.CertificatePath,
            Environment.GetEnvironmentVariable("TKB_CERTIFICATE_PASSWORD")));
});

var bundledOcr = Path.Combine(appRoot, "ocr", "tesseract.exe");
var tesseract = config["tesseract"] ?? (File.Exists(bundledOcr) ? bundledOcr : null);
var tessdata = config["tessdata"] ?? (File.Exists(bundledOcr) ? Path.Combine(appRoot, "ocr", "tessdata") : null);
Dictionary<string, string>? mappings = config["source-roots"] is { } mappingsFile
    ? JsonSerializer.Deserialize<Dictionary<string, string>>(File.ReadAllText(mappingsFile), json)
    : null;
var knowledge = new KnowledgeStore(root, new StorageOptions(tesseract, tessdata, mappings));
using var ownerLock = new FileStream(Path.Combine(root, "host.lock"), FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);
builder.Services.AddSingleton(knowledge);
builder.Services.AddSingleton(new ModelCatalog(modelRoot, Path.Combine(appRoot, "model-catalog.json")));
builder.Services.AddSingleton(provider => new EmbeddingService(
    provider.GetRequiredService<KnowledgeStore>(), provider.GetRequiredService<ModelCatalog>(),
    config["embedding-model"] ?? EmbeddingService.DefaultModel, threads,
    config.GetValue("background-indexing", true), provider.GetRequiredService<ILogger<EmbeddingService>>()));
builder.Services.AddHostedService(provider => provider.GetRequiredService<EmbeddingService>());
builder.Services.AddSingleton(provider => new GeneratorService(provider.GetRequiredService<ModelCatalog>(), appRoot, threads,
    provider.GetRequiredService<ILogger<GeneratorService>>()));
builder.Services.AddSingleton<SearchService>();
builder.Services.AddSingleton<ImportQueue>();
builder.Services.AddHostedService(provider => provider.GetRequiredService<ImportQueue>());
builder.Services.AddSingleton(new SemaphoreSlim(Math.Clamp(config.GetValue("search-concurrency", 2), 1, 8) + 4));

var app = builder.Build();
var store = app.Services.GetRequiredService<KnowledgeStore>();
var embeddings = app.Services.GetRequiredService<EmbeddingService>();
var models = app.Services.GetRequiredService<ModelCatalog>();
var generator = app.Services.GetRequiredService<GeneratorService>();
var searches = app.Services.GetRequiredService<SearchService>();
var imports = app.Services.GetRequiredService<ImportQueue>();
var searchSlots = app.Services.GetRequiredService<SemaphoreSlim>();
var executionSlots = new SemaphoreSlim(Math.Clamp(config.GetValue("search-concurrency", 2), 1, 8));
var localSecret = localToken is null ? null : SHA256.HashData(Encoding.UTF8.GetBytes(localToken));
localToken = null;

app.Use(async (context, next) =>
{
    context.Response.Headers.CacheControl = "no-store";
    context.Response.Headers["X-Content-Type-Options"] = "nosniff";
    if (!context.Request.Headers.Authorization.ToString().StartsWith("Bearer ", StringComparison.Ordinal))
    {
        context.Response.StatusCode = 401;
        return;
    }
    var provided = SHA256.HashData(Encoding.UTF8.GetBytes(context.Request.Headers.Authorization.ToString()[7..]));
    if (lan is null && localSecret is not null && CryptographicOperations.FixedTimeEquals(provided, localSecret))
        context.Items["local"] = true;
    else if (lan is not null && context.Request.IsHttps &&
        lan.Identities.FirstOrDefault(identity => CryptographicOperations.FixedTimeEquals(
            provided, Convert.FromHexString(identity.TokenSha256))) is { } identity)
        context.Items["collections"] = identity.Collections;
    else
    {
        context.Response.StatusCode = 401;
        return;
    }
    try
    {
        await next(context);
    }
    catch (OperationCanceledException) when (context.RequestAborted.IsCancellationRequested) { }
    catch (Exception error)
    {
        app.Logger.LogError(error, "Request failed on {Path}", context.Request.Path);
        if (!context.Response.HasStarted)
        {
            var status = error switch
            {
                ArgumentException => 400,
                FileNotFoundException or DirectoryNotFoundException => 404,
                InvalidOperationException => 409,
                _ => 500
            };
            context.Response.StatusCode = status;
            await context.Response.WriteAsJsonAsync(new
            {
                error = Local(context) && status < 500 ? error.Message : "The operation could not be completed."
            });
        }
    }
});

app.MapGet("/health", (HttpContext context) => Results.Ok(new
{
    app = "Technical Knowledge Base", api = 1, mode = lan is null ? "loopback" : "lan",
    indexVersion = Local(context) ? store.IndexVersion : null,
    knowledgeBase = Local(context) ? root : null,
    threads, ocr = tesseract is not null, embeddings = embeddings.Status,
    generation = generator.Available, revision = "0.1.0"
}));
app.MapGet("/collections", (HttpContext context) =>
    Results.Ok(store.ListCollections().Where(collection => Allowed(context)?.Contains(collection) ?? true)));
app.MapPost("/search", async (HttpContext context, SearchRequest request) =>
{
    Validate(request);
    if (!await searchSlots.WaitAsync(0, context.RequestAborted))
        return Results.Json(new { error = "Search queue is full." }, statusCode: 429);
    try
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(context.RequestAborted);
        timeout.CancelAfter(TimeSpan.FromSeconds(30));
        try
        {
            await executionSlots.WaitAsync(timeout.Token);
            try { return Results.Ok(await Task.Run(() => searches.Search(request, Allowed(context), timeout.Token), timeout.Token)); }
            finally { executionSlots.Release(); }
        }
        catch (OperationCanceledException) when (!context.RequestAborted.IsCancellationRequested)
        { return Results.Json(new { error = "Search timed out." }, statusCode: 504); }
    }
    finally { searchSlots.Release(); }
});
app.MapPost("/generate", async (HttpContext context, SearchRequest request) =>
{
    Validate(request);
    if (!generator.TryAcquire())
    {
        context.Response.StatusCode = 429;
        await context.Response.WriteAsJsonAsync(new { error = "Another generation is running." });
        return;
    }
    try
    {
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(context.RequestAborted);
        deadline.CancelAfter(TimeSpan.FromMinutes(2));
        await generator.Stream(context, request, searches.Search(request with { Answer = "sources" }, Allowed(context), deadline.Token), deadline.Token);
    }
    finally { generator.Release(); }
});
app.MapGet("/source/{id}", (HttpContext context, string id) =>
{
    var source = store.GetSource(id, Allowed(context));
    if (source is null) return Results.NotFound();
    return Results.Ok(Local(context) ? source : source with { Path = "" });
});
app.MapGet("/source/{id}/file", (HttpContext context, string id) =>
{
    var source = store.GetSource(id, Allowed(context));
    return source is not null && File.Exists(source.Path)
        ? Results.File(source.Path, "application/octet-stream", source.Filename, enableRangeProcessing: true)
        : Results.NotFound();
});
app.MapGet("/source/{id}/preview", (HttpContext context, string id) =>
{
    var preview = store.RenderPreview(id, Allowed(context));
    return preview is null ? Results.NotFound() : Results.Bytes(preview, "image/png");
});
app.MapPost("/import", (HttpContext context, ImportBatch batch) => Local(context)
    ? imports.Enqueue(batch) is { } job ? Results.Accepted($"/jobs/{job.Id}", job)
        : Results.Json(new { error = "Import queue is full." }, statusCode: 429)
    : Results.StatusCode(403));
app.MapGet("/jobs/{id}", (HttpContext context, string id) => Local(context)
    ? imports.Get(id) is { } job ? Results.Ok(job) : Results.NotFound() : Results.StatusCode(403));
app.MapDelete("/jobs/{id}", (HttpContext context, string id) => Local(context)
    ? imports.Cancel(id) ? Results.Accepted() : Results.NotFound() : Results.StatusCode(403));
app.MapGet("/notes", (HttpContext context) => Local(context) ? Results.Ok(store.ListNotes()) : Results.StatusCode(403));
app.MapGet("/notes/{id}/history", (HttpContext context, string id) =>
    Local(context) ? Results.Ok(store.ListNoteHistory(id)) : Results.StatusCode(403));
app.MapPost("/notes", (HttpContext context, NoteInput input) =>
{
    if (!Local(context)) return Results.StatusCode(403);
    var note = store.SaveNote(input);
    embeddings.Schedule();
    return Results.Ok(note);
});
app.MapDelete("/notes/{id}", (HttpContext context, string id) =>
{
    if (!Local(context)) return Results.StatusCode(403);
    store.DeleteNote(id);
    return Results.NoContent();
});
app.MapDelete("/documents/{id}", (HttpContext context, string id) =>
    Local(context) ? store.DeleteDocument(id) ? Results.NoContent() : Results.NotFound() : Results.StatusCode(403));
app.MapGet("/models", (HttpContext context) => Local(context) ? Results.Ok(models.List()) : Results.StatusCode(403));
app.MapPost("/models/{id}/download", async (HttpContext context, string id) =>
{
    if (!Local(context)) return Results.StatusCode(403);
    await models.Download(id, context.RequestAborted);
    embeddings.Schedule();
    return Results.Ok(models.List());
});
app.MapDelete("/models/{id}", async (HttpContext context, string id) =>
{
    if (!Local(context)) return Results.StatusCode(403);
    if (!generator.TryAcquire()) return Results.StatusCode(409);
    try
    {
        await generator.Stop();
        await embeddings.Unload(context.RequestAborted);
        models.Remove(id);
        return Results.Ok(models.List());
    }
    finally { generator.Release(); }
});
app.MapPost("/snapshot/create", (HttpContext context, SnapshotRequest request) =>
    Local(context) ? Results.Ok(store.CreateSnapshot(request.Path)) : Results.StatusCode(403));
app.MapPost("/snapshot/activate", (HttpContext context, SnapshotRequest request) =>
{
    if (!Local(context)) return Results.StatusCode(403);
    var manifestPath = Path.Combine(request.Path, "manifest.json");
    var manifest = JsonSerializer.Deserialize<SnapshotInfo>(File.ReadAllText(manifestPath),
        new JsonSerializerOptions(JsonSerializerDefaults.Web) { PropertyNameCaseInsensitive = true });
    if (manifest is null) return Results.BadRequest();
    if (manifest.VectorFingerprints.Count > 0 && (!manifest.VectorFingerprints.All(embeddings.Accepts) ||
        !manifest.VectorFingerprints.Contains(embeddings.CurrentFingerprint)))
        return Results.BadRequest(new { error = "Publication embedding fingerprints do not match the selected adapter." });
    var required = manifest.VectorFingerprints.ToHashSet();
    try { store.ActivateSnapshot(request.Path, required, context.RequestAborted); }
    catch (InvalidDataException error) { return Results.BadRequest(new { error = error.Message }); }
    embeddings.Schedule();
    return Results.Ok(new { indexVersion = store.IndexVersion });
});
app.MapPost("/snapshot/rollback", (HttpContext context) =>
    Local(context) ? Results.Ok(new { rolledBack = store.RollbackSnapshot(context.RequestAborted) }) : Results.StatusCode(403));
app.MapPost("/restore", (HttpContext context, SnapshotRequest request) =>
{
    if (!Local(context)) return Results.StatusCode(403);
    store.Restore(request.Path);
    embeddings.Schedule();
    return Results.Ok(new { indexVersion = store.IndexVersion });
});
app.MapPost("/backup", (HttpContext context, SnapshotRequest request) =>
{
    if (!Local(context)) return Results.StatusCode(403);
    store.Backup(request.Path);
    return Results.Ok();
});
app.MapPost("/shutdown", (HttpContext context) =>
{
    if (!Local(context)) return Results.StatusCode(403);
    context.Response.OnCompleted(() => { app.Lifetime.StopApplication(); return Task.CompletedTask; });
    return Results.Ok();
});
if (config.GetValue("diagnostics", false))
    app.MapPost("/diagnostics/embedding", (HttpContext context, SearchRequest request) =>
        Local(context) ? Results.Ok(embeddings.Diagnose(request.Query, request.Mode != "vector", context.RequestAborted)) : Results.StatusCode(403));

await app.StartAsync();
if (config["ready"] is { } ready)
{
    var addresses = app.Services.GetRequiredService<IServer>().Features.Get<IServerAddressesFeature>()!;
    var temporary = ready + ".tmp";
    await File.WriteAllTextAsync(temporary, addresses.Addresses.Single());
    File.Move(temporary, ready, true);
}
var parentMonitor = parentPid > 0 ? WatchParent(parentPid, app.Lifetime) : Task.CompletedTask;
await app.WaitForShutdownAsync();
await parentMonitor;
await app.DisposeAsync();

static bool Local(HttpContext context) => context.Items.ContainsKey("local");
static IReadOnlyList<string>? Allowed(HttpContext context) =>
    context.Items.TryGetValue("collections", out var value) ? (string[])value! : null;
static void Validate(SearchRequest request)
{
    if (string.IsNullOrWhiteSpace(request.Query) || request.Query.Length > 1800 ||
        request.Mode is not ("bm25" or "vector" or "hybrid"))
        throw new ArgumentException("Provide a query of 1–1800 characters and a supported retrieval mode.");
}
static async Task WatchParent(int pid, IHostApplicationLifetime lifetime)
{
    try
    {
        using var parent = Process.GetProcessById(pid);
        await parent.WaitForExitAsync(lifetime.ApplicationStopping);
        lifetime.StopApplication();
    }
    catch (ArgumentException) { lifetime.StopApplication(); }
    catch (OperationCanceledException) { }
}
