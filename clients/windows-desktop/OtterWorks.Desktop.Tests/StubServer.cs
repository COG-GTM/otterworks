using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading.Tasks;
using OtterWorks.Desktop.Services;

namespace OtterWorks.Desktop.Tests
{
    /// <summary>A request the stub gateway received.</summary>
    public sealed class RecordedRequest
    {
        public string Method { get; set; }

        public string PathAndQuery { get; set; }

        public string Authorization { get; set; }

        public string ContentType { get; set; }

        public string Body { get; set; }
    }

    /// <summary>
    /// Minimal stand-in for the OtterWorks API gateway on a random loopback port. Responses are
    /// routed by "METHOD /path" (query string ignored); unmatched requests get a 404.
    /// </summary>
    public sealed class StubServer : IDisposable
    {
        private readonly HttpListener _listener = new HttpListener();
        private readonly ConcurrentDictionary<string, (int Status, string Body)> _routes =
            new ConcurrentDictionary<string, (int Status, string Body)>();

        private readonly ConcurrentQueue<RecordedRequest> _requests = new ConcurrentQueue<RecordedRequest>();

        public StubServer()
        {
            int port = FreePort();
            BaseUrl = $"http://127.0.0.1:{port}/api/v1";
            _listener.Prefixes.Add($"http://127.0.0.1:{port}/");
            _listener.Start();
            _ = Task.Run(ServeAsync);
        }

        public string BaseUrl { get; }

        public AppSettings Settings => new AppSettings { ApiBaseUrl = BaseUrl };

        public IReadOnlyCollection<RecordedRequest> Requests => _requests.ToArray();

        public static int FreePort()
        {
            var probe = new TcpListener(IPAddress.Loopback, 0);
            probe.Start();
            int port = ((IPEndPoint)probe.LocalEndpoint).Port;
            probe.Stop();
            return port;
        }

        public StubServer Respond(string method, string path, int status, string body)
        {
            _routes[$"{method} /api/v1{path}"] = (status, body);
            return this;
        }

        public void Dispose()
        {
            _listener.Close();
        }

        private async Task ServeAsync()
        {
            while (_listener.IsListening)
            {
                HttpListenerContext context;
                try
                {
                    context = await _listener.GetContextAsync().ConfigureAwait(false);
                }
                catch (Exception) when (!_listener.IsListening)
                {
                    return;
                }
                catch (HttpListenerException)
                {
                    return;
                }

                HttpListenerRequest request = context.Request;
                string body;
                using (var reader = new StreamReader(request.InputStream, Encoding.UTF8))
                {
                    body = await reader.ReadToEndAsync().ConfigureAwait(false);
                }

                _requests.Enqueue(new RecordedRequest
                {
                    Method = request.HttpMethod,
                    PathAndQuery = request.Url.PathAndQuery,
                    Authorization = request.Headers["Authorization"],
                    ContentType = request.ContentType,
                    Body = body,
                });

                (int Status, string Body) response;
                if (!_routes.TryGetValue($"{request.HttpMethod} {request.Url.AbsolutePath}", out response))
                {
                    response = (404, "{\"error\":\"not found\"}");
                }

                byte[] bytes = Encoding.UTF8.GetBytes(response.Body ?? string.Empty);
                context.Response.StatusCode = response.Status;
                context.Response.ContentType = "application/json";
                context.Response.ContentLength64 = bytes.Length;
                await context.Response.OutputStream.WriteAsync(bytes, 0, bytes.Length).ConfigureAwait(false);
                context.Response.Close();
            }
        }
    }

    /// <summary>Canned gateway payloads shaped like the real auth and document services.</summary>
    public static class Payloads
    {
        public const string Auth =
            "{\"accessToken\":\"access-1\",\"refreshToken\":\"refresh-1\",\"tokenType\":\"Bearer\",\"expiresIn\":900," +
            "\"user\":{\"id\":\"u-1\",\"email\":\"otter@example.com\",\"displayName\":\"Olive Otter\"}}";

        public const string TwoDocuments =
            "{\"items\":[" +
            "{\"id\":\"d-1\",\"title\":\"Roadmap\",\"content\":\"\",\"content_type\":\"text/plain\",\"owner_id\":\"u-1\"," +
            "\"folder_id\":null,\"is_deleted\":false,\"word_count\":12,\"version\":3," +
            "\"created_at\":\"2026-01-02T03:04:05Z\",\"updated_at\":\"2026-01-03T00:00:00+02:00\"}," +
            "{\"id\":\"d-2\",\"title\":\"Notes\",\"owner_id\":\"u-1\"}]," +
            "\"total\":2,\"page\":1,\"size\":50,\"pages\":1}";

        public const string EmptyDocuments = "{\"items\":[],\"total\":0,\"page\":1,\"size\":50,\"pages\":0}";
    }
}
