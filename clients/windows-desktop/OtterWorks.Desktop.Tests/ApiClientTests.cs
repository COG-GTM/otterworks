using System;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Newtonsoft.Json.Linq;
using OtterWorks.Desktop.Models;
using OtterWorks.Desktop.Services;
using Xunit;

namespace OtterWorks.Desktop.Tests
{
    public class ApiClientTests
    {
        [Fact]
        public async Task LoginPostsCamelCaseBodyAndParsesAuthResponse()
        {
            using var server = new StubServer(200,
                "{\"accessToken\":\"tok\",\"refreshToken\":\"ref\",\"tokenType\":\"Bearer\",\"expiresIn\":900," +
                "\"user\":{\"id\":\"u1\",\"email\":\"a@b.c\",\"displayName\":\"Ann\"}}");
            var client = new OtterWorksApiClient(server.Settings, new SessionState(false));

            AuthResponse response = await client.LoginAsync("a@b.c", "secret123");

            Assert.Equal("POST", server.Method);
            Assert.Equal("/api/v1/auth/login", server.Path);
            JObject body = JObject.Parse(server.Body);
            Assert.Equal("a@b.c", (string)body["email"]);
            Assert.Equal("secret123", (string)body["password"]);
            Assert.Null(server.Authorization);
            Assert.Equal("tok", response.AccessToken);
            Assert.Equal(900, response.ExpiresIn);
            Assert.Equal("Ann", response.User.DisplayName);
        }

        [Fact]
        public async Task GetDocumentsSendsBearerTokenAndParsesSnakeCase()
        {
            using var server = new StubServer(200,
                "{\"items\":[{\"id\":\"d1\",\"title\":\"Plan\",\"owner_id\":\"u1\",\"word_count\":3," +
                "\"version\":1,\"is_deleted\":false,\"created_at\":\"2026-01-02T03:04:05Z\"}]," +
                "\"total\":1,\"page\":1,\"size\":50,\"pages\":1}");
            var session = new SessionState(false);
            session.SetSession(new AuthResponse { AccessToken = "tok" });
            var client = new OtterWorksApiClient(server.Settings, session);

            DocumentListResponse result = await client.GetDocumentsAsync();

            Assert.Equal("GET", server.Method);
            Assert.Equal("/api/v1/documents?page=1&size=50", server.Path);
            Assert.Equal("Bearer tok", server.Authorization);
            Document doc = Assert.Single(result.Items);
            Assert.Equal("Plan", doc.Title);
            Assert.Equal("u1", doc.OwnerId);
            Assert.Equal(3, doc.WordCount);
            Assert.Equal(new DateTimeOffset(2026, 1, 2, 3, 4, 5, TimeSpan.Zero), doc.CreatedAt);
        }

        [Fact]
        public async Task CreateDocumentPostsTitleWithBearerToken()
        {
            using var server = new StubServer(201, "{\"id\":\"d2\",\"title\":\"Notes\"}");
            var session = new SessionState(false);
            session.SetSession(new AuthResponse { AccessToken = "tok" });
            var client = new OtterWorksApiClient(server.Settings, session);

            Document created = await client.CreateDocumentAsync("Notes");

            Assert.Equal("POST", server.Method);
            Assert.Equal("/api/v1/documents", server.Path);
            Assert.Equal("Bearer tok", server.Authorization);
            Assert.Equal("Notes", (string)JObject.Parse(server.Body)["title"]);
            Assert.Equal("d2", created.Id);
        }

        [Fact]
        public async Task ErrorResponseSurfacesServerMessage()
        {
            using var server = new StubServer(401, "{\"message\":\"Invalid credentials\"}");
            var client = new OtterWorksApiClient(server.Settings, new SessionState(false));

            ApiException ex = await Assert.ThrowsAsync<ApiException>(() => client.LoginAsync("a@b.c", "bad"));

            Assert.Equal(HttpStatusCode.Unauthorized, ex.StatusCode);
            Assert.Equal("Invalid credentials", ex.Message);
        }

        [Fact]
        public async Task UnreachableBackendPreservesTheExactLegacyMessage()
        {
            using var http = new HttpClient(new StubHandler(_ => Task.FromException<HttpResponseMessage>(
                new HttpRequestException("Connection refused (socket diagnostic)."))));
            var client = new OtterWorksApiClient(new AppSettings(), new SessionState(false), http);

            ApiException ex = await Assert.ThrowsAsync<ApiException>(() => client.GetFilesAsync());

            Assert.Equal((HttpStatusCode)0, ex.StatusCode);
            Assert.Equal(
                "Could not reach the OtterWorks backend. Verify it is running and that the " +
                "API base URL is correct.\n\nAn error occurred while sending the request.",
                ex.Message);
        }

        [Fact]
        public async Task RequestTimeoutKeepsItsOwnMessage()
        {
            using var http = new HttpClient(new StubHandler(async cancellationToken =>
            {
                await Task.Delay(TimeSpan.FromSeconds(5), cancellationToken);
                throw new InvalidOperationException("HttpClient did not cancel its timed-out request.");
            }))
            {
                Timeout = TimeSpan.FromMilliseconds(250)
            };
            var client = new OtterWorksApiClient(new AppSettings(), new SessionState(false), http);

            ApiException ex = await Assert.ThrowsAsync<ApiException>(() => client.GetFilesAsync());

            Assert.Equal((HttpStatusCode)0, ex.StatusCode);
            Assert.Equal(
                "The request to the OtterWorks backend timed out. Verify the server is running and responsive.",
                ex.Message);
        }

        [Fact]
        public async Task HttpUnavailableResponseKeepsItsStatusAndBackendMessage()
        {
            using var http = new HttpClient(new StubHandler(_ => Task.FromResult(
                new HttpResponseMessage(HttpStatusCode.ServiceUnavailable)
                {
                    Content = new StringContent("{\"detail\":\"Scheduled maintenance\"}", Encoding.UTF8, "application/json")
                })));
            var client = new OtterWorksApiClient(new AppSettings(), new SessionState(false), http);

            ApiException ex = await Assert.ThrowsAsync<ApiException>(() => client.GetFilesAsync());

            Assert.Equal(HttpStatusCode.ServiceUnavailable, ex.StatusCode);
            Assert.Equal("Scheduled maintenance", ex.Message);
        }

        [Fact]
        public void SettingsFallBackToLocalGateway()
        {
            AppSettings settings = AppSettings.Load();
            Assert.Equal("http://localhost:8080/api/v1", settings.ApiBaseUrl);
            Assert.False(settings.PersistTokens);
        }

        /// <summary>
        /// Runs register → create → list → login against a real gateway when
        /// OTTERWORKS_API_BASE_URL is set (e.g. http://localhost:8080/api/v1).
        /// </summary>
        [Fact]
        public async Task EndToEndAgainstLiveGateway()
        {
            string baseUrl = Environment.GetEnvironmentVariable("OTTERWORKS_API_BASE_URL");
            Assert.SkipWhen(string.IsNullOrEmpty(baseUrl), "OTTERWORKS_API_BASE_URL is not set");

            var settings = new AppSettings { ApiBaseUrl = baseUrl };
            var session = new SessionState(false);
            var client = new OtterWorksApiClient(settings, session);
            string email = $"desktop-{Guid.NewGuid():N}@example.com";
            const string password = "Password123!";

            AuthResponse registered = await client.RegisterAsync("Desktop Test", email, password);
            Assert.False(string.IsNullOrEmpty(registered.AccessToken));
            session.SetSession(registered);

            Assert.Empty((await client.GetDocumentsAsync()).Items);
            Document created = await client.CreateDocumentAsync("Desktop .NET 10 doc");
            Assert.Equal("Desktop .NET 10 doc", created.Title);

            session.Clear();
            session.SetSession(await client.LoginAsync(email, password));
            DocumentListResponse docs = await client.GetDocumentsAsync();
            Assert.Contains(docs.Items, d => d.Id == created.Id);

            Assert.NotNull(await client.GetFilesAsync());
        }

        private sealed class StubHandler : HttpMessageHandler
        {
            private readonly Func<CancellationToken, Task<HttpResponseMessage>> _send;

            public StubHandler(Func<CancellationToken, Task<HttpResponseMessage>> send)
            {
                _send = send;
            }

            protected override Task<HttpResponseMessage> SendAsync(
                HttpRequestMessage request, CancellationToken cancellationToken) => _send(cancellationToken);
        }

        private sealed class StubServer : IDisposable
        {
            private readonly HttpListener _listener = new HttpListener();
            private readonly Task _loop;

            public StubServer(int status, string responseJson)
            {
                int port = FreePort();
                _listener.Prefixes.Add($"http://127.0.0.1:{port}/");
                _listener.Start();
                Settings = new AppSettings { ApiBaseUrl = $"http://127.0.0.1:{port}/api/v1/" };
                _loop = Task.Run(async () =>
                {
                    HttpListenerContext ctx = await _listener.GetContextAsync();
                    Method = ctx.Request.HttpMethod;
                    Path = ctx.Request.RawUrl;
                    Authorization = ctx.Request.Headers["Authorization"];
                    using (var reader = new StreamReader(ctx.Request.InputStream, Encoding.UTF8))
                    {
                        Body = await reader.ReadToEndAsync();
                    }

                    byte[] bytes = Encoding.UTF8.GetBytes(responseJson);
                    ctx.Response.StatusCode = status;
                    ctx.Response.ContentType = "application/json";
                    await ctx.Response.OutputStream.WriteAsync(bytes, 0, bytes.Length);
                    ctx.Response.Close();
                });
            }

            public AppSettings Settings { get; }

            public string Method { get; private set; }

            public string Path { get; private set; }

            public string Authorization { get; private set; }

            public string Body { get; private set; }

            public static int FreePort()
            {
                var probe = new TcpListener(IPAddress.Loopback, 0);
                probe.Start();
                int port = ((IPEndPoint)probe.LocalEndpoint).Port;
                probe.Stop();
                return port;
            }

            public void Dispose()
            {
                _listener.Stop();
                _listener.Close();
            }
        }
    }
}
