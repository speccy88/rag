# Architecture and deployment

The desktop executable hosts inbox Windows PowerShell 5.1 in a .NET Framework STA runspace. WPF layout lives in XAML and interface resources are JSON. The desktop bridge uses .NET Framework HTTP tasks and a dispatcher timer to apply results. A separate self-contained .NET 10 x64 Kestrel process handles ingestion, SQLite and inference. The two runtimes communicate over authenticated loopback HTTP and do not load each other's assemblies. The launcher requests an ephemeral port by default and gives the backend an ephemeral bearer token through the child environment.

The backend limits admitted searches, uses synchronous SQLite calls on worker threads, and uses a single bounded import queue. It dispatches neural indexing separately. CPU ONNX vectors use the shipped tokenizer with model-specific pooling and overlapping token windows. SQLite applies collection, access and revision filters before ranking. The current hybrid profile gives lexical and vector ranks equal weight with a reciprocal rank constant of 12, using up to 40 candidates per branch for a typical request. Requests for more than 40 results expand the depth to the requested number. The ranker considers equipment identifiers, literal section and fault numbers, explicit source language and a versioned English/French industrial vocabulary. The API exposes the profile name. E5-small runs in its own vector space. Source evidence remains in its original language. PDFium/Skia render page previews and PdfPig extracts native text. Tesseract processes scans in a separate process.

The generation endpoint owns a separate llama.cpp CPU server with one active slot, explicit zero GPU offload, 2,048 context tokens, greedy decoding, seed 42, a 128-token cap and Qwen3 reasoning off. It checks citation IDs and number presence in cited anchors. Those checks do not establish that a number is attached to the right equipment or operating condition. The structured-fact mode preserves the stored value, unit, conditions and source. A bounded conversion path handles simple pressure units in explicit code.

## Local data and snapshots

The database and writable overlay live on a local volume. A snapshot uses the SQLite backup facility, a versioned manifest, portable object paths, a validated staging directory and a version pointer. Use one owning process. Other computers should use HTTPS, or create independent local copies from a completed snapshot.

```powershell
py -3.12 scripts/benchmark.py --index-only --output artifacts/laptop-index --snapshot artifacts/publication-v1
```

Copy the completed publication directory, including its manifest and all listed files. On the other machine, open a writable local knowledge base, then use **Knowledge base → Activate** and enter the publication directory. The server refuses incompatible model fingerprints. Use **Rollback** to reactivate the previous version. Use `--source-roots C:\path\collections.json` with a JSON mapping of collection names to roots for separately managed collection-relative sources, where the source metadata opts out of object copying.

## Explicit LAN reader

The shipped profile uses TLS and independent scoped bearer credentials. The collection policy is curated sharing. Import and copy only content authorized for the users of a named collection. Cached evidence, source metadata, originals, previews and generation all enforce the same server-side collection scope. This deployment uses the backend's read-only LAN API. Import, publisher functions and note administration are local. Existing source NTFS/SMB permissions are not synchronized into the search index.

1. Provision a trusted server certificate with a DNS subject alternative name for the listener. Store the PFX and its password with appropriate account access. The WPF client performs normal platform certificate and hostname validation.
2. Generate a random bearer token of at least 32 characters per identity. Store only SHA-256 digests in the profile and distribute tokens through the organization's normal secret-sharing procedure.
3. Stop the loopback host for this data folder. Start the release backend with an explicit profile and a certificate password in the process environment.

```powershell
$env:TKB_CERTIFICATE_PASSWORD = '<password from the protected deployment store>'
.\backend\TechnicalKnowledgeBase.Server.exe --root 'C:\KnowledgeBase' --app-root "$PWD" --lan-profile 'C:\Config\lan.json'
```

In the WPF **Settings**, enter the HTTPS address and token for this session. Only authorized network administrators should configure a firewall allowance. The launcher leaves the firewall unchanged. Windows integrated authentication requires a separate deployment integration. Use a domain test account and two physical clients to verify certificate trust, DNS, identity, denied collections and Windows Authentication before claiming domain acceptance.

Example profile fields are in [lan.example.json](../config/lan.example.json). Release evidence distinguishes local-host TLS and ACL tests from a second physical computer.
