# Third-party inventory

The release SHA-256 listing identifies every included file. Exact dependency versions and reference source locations are in the two NuGet lockfiles and the model manifests. Public manufacturer originals are reproducible using the corpus manifest and are excluded from the application and model archives.

| Component | Release or role | Terms and source |
| --- | --- | --- |
| Microsoft .NET / ASP.NET Core | 10.0.12 self-contained Windows x64 | [Microsoft runtime license](https://github.com/dotnet/runtime/blob/main/LICENSE.TXT) |
| Windows PowerShell / WPF | Inbox Windows components | [Windows PowerShell 5.1 documentation](https://learn.microsoft.com/en-us/powershell/scripting/windows-powershell/starting-windows-powershell) |
| Microsoft.Data.Sqlite, SQLitePCLRaw | Pinned in lockfile | [EF Core MIT](https://github.com/dotnet/efcore/blob/main/LICENSE.txt), [SQLitePCLRaw Apache-2.0](https://github.com/ericsink/SQLitePCL.raw/blob/main/LICENSE.TXT), [SQLite public domain](https://sqlite.org/copyright.html) |
| ONNX Runtime | 1.24.4 CPU C# | [MIT and third-party notices](https://github.com/microsoft/onnxruntime/tree/v1.24.4) |
| Tokenizers.DotNet / Hugging Face tokenizers | 1.4.1 Windows x64 wrapper and Rust tokenizer | [MIT](https://github.com/sappho192/Tokenizers.DotNet/blob/main/LICENSE), [Apache-2.0](https://github.com/huggingface/tokenizers/blob/main/LICENSE) |
| PdfPig | 0.1.16 native-text extraction | [Apache-2.0](https://github.com/UglyToad/PdfPig/blob/master/LICENSE) |
| PDFtoImage, PDFium, SkiaSharp | Pinned in lockfile | [MIT](https://github.com/sungaila/PDFtoImage), [PDFium notices](https://pdfium.googlesource.com/pdfium/+/main/LICENSE), [SkiaSharp notices](https://github.com/mono/SkiaSharp/blob/main/LICENSE.md) |
| Tesseract OCR | Local Windows 5.4.0 assembly and original language data | [Tesseract Apache-2.0](https://github.com/tesseract-ocr/tesseract/blob/5.4.0/LICENSE), [tessdata terms](https://github.com/tesseract-ocr/tessdata/blob/main/LICENSE), [Windows package route](https://github.com/UB-Mannheim/tesseract/wiki) |
| Visual C++ release CRT | App-local files from the Visual Studio Redistributable directory where available | [Microsoft redistribution terms](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files) |
| llama.cpp | b12977 Windows x64 CPU | [MIT](https://github.com/ggml-org/llama.cpp/blob/b12977/LICENSE), [release](https://github.com/ggml-org/llama.cpp/releases/tag/b12977). The library pack includes its LLVM OpenMP license. |
| Granite 107M multilingual | Local FP32 ONNX export | [Apache-2.0, pinned source](https://huggingface.co/ibm-granite/granite-embedding-107m-multilingual/tree/d6cffd338414d6a1c1f5decfad5fec62eebc90d5) |
| E5 multilingual small | Official FP32 ONNX | [MIT, pinned source](https://huggingface.co/intfloat/multilingual-e5-small/tree/614241f622f53c4eeff9890bdc4f31cfecc418b3) |
| Qwen3, Qwen2.5 and SmolLM2 | Optional GGUF model pack | Apache-2.0, artifact source and conversion SHA-256 in `experiments/generation-artifacts.json` |

Research-only candidates use their individual registry terms. The optional cmarkea noncommercial model and the revenue-conditioned Liquid AI model are excluded from workplace packs.
