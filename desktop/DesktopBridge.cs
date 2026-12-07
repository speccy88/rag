using System;
using System.Collections.Concurrent;
using System.Diagnostics;
using System.IO;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace TechnicalKnowledgeBase
{
    public static class DesktopBridge
    {
        public static Process Start(string executable, string[] arguments, string token, string log)
        {
            var start = new ProcessStartInfo(executable)
            {
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardError = true,
                RedirectStandardOutput = true, StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8,
                Arguments = string.Join(" ", Array.ConvertAll(arguments, Quote))
            };
            start.EnvironmentVariables["TKB_LOCAL_TOKEN"] = token;
            var process = Process.Start(start);
            var logLock = new object();
            DataReceivedEventHandler write = delegate(object sender, DataReceivedEventArgs data)
            {
                if (data.Data == null) return;
                lock (logLock) { try { File.AppendAllText(log, data.Data + Environment.NewLine); } catch (IOException) { } }
            };
            process.OutputDataReceived += write;
            process.ErrorDataReceived += write;
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
            return process;
        }

        private static string Quote(string value)
        {
            const char quote = (char)34;
            const char slash = (char)92;
            var output = new StringBuilder().Append(quote);
            var consecutiveSlashes = 0;
            foreach (var character in value)
            {
                if (character == slash)
                {
                    consecutiveSlashes++;
                    continue;
                }
                output.Append(slash, character == quote ? consecutiveSlashes * 2 + 1 : consecutiveSlashes);
                output.Append(character);
                consecutiveSlashes = 0;
            }
            return output.Append(slash, consecutiveSlashes * 2).Append(quote).ToString();
        }

        public static HttpClient Client(string endpoint, string token)
        {
            var client = new HttpClient(new HttpClientHandler { UseProxy = false });
            client.BaseAddress = new Uri(endpoint.TrimEnd('/') + "/");
            client.Timeout = Timeout.InfiniteTimeSpan;
            client.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", token);
            return client;
        }

        public static async Task<byte[]> Send(HttpClient client, string verb, string path, string json, CancellationToken cancellation)
        {
            using (var message = new HttpRequestMessage(new HttpMethod(verb), path))
            {
                if (!string.IsNullOrEmpty(json)) message.Content = new StringContent(json, Encoding.UTF8, "application/json");
                using (var response = await client.SendAsync(message, cancellation).ConfigureAwait(false))
                {
                    var result = await response.Content.ReadAsByteArrayAsync().ConfigureAwait(false);
                    if (!response.IsSuccessStatusCode)
                        throw new InvalidOperationException(((int)response.StatusCode).ToString() + " " + Encoding.UTF8.GetString(result));
                    return result;
                }
            }
        }

        public static Task Stream(HttpClient client, string path, string json, ConcurrentQueue<string> lines, CancellationToken cancellation)
        {
            return Task.Run(async delegate
            {
                using (var message = new HttpRequestMessage(HttpMethod.Post, path))
                {
                    message.Content = new StringContent(json, Encoding.UTF8, "application/json");
                    using (var response = await client.SendAsync(message, HttpCompletionOption.ResponseHeadersRead, cancellation).ConfigureAwait(false))
                    {
                        response.EnsureSuccessStatusCode();
                        using (var stream = await response.Content.ReadAsStreamAsync().ConfigureAwait(false))
                        using (cancellation.Register(delegate { stream.Close(); }))
                        using (var reader = new StreamReader(stream))
                        {
                            string line;
                            while ((line = await reader.ReadLineAsync().ConfigureAwait(false)) != null)
                            {
                                cancellation.ThrowIfCancellationRequested();
                                lines.Enqueue(line);
                            }
                        }
                    }
                }
            }, cancellation);
        }
    }
}
