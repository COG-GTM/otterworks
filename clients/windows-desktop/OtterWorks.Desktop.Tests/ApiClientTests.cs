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
            var handler = new RecordingHandler(HttpStatusCode.OK,
                "{\"accessToken\":\"tok\",\"refreshToken\":\"ref\",\"tokenType\":\"Bearer\",\"expiresIn\":900," +
                "\"user\":{\"id\":\"u1\",\"email\":\"a@b.c\",\"displayName\":\"Ann\"}}");
            using var http = new HttpClient(handler);
            var client = new OtterWorksApiClient(StubSettings, new SessionState(false), http);

            AuthResponse response = await client.LoginAsync("a@b.c", "secret123");

            Assert.Equal("POST", handler.Method);
            Assert.Equal("/api/v1/auth/login", handler.Path);
            JObject body = JObject.Parse(handler.Body);
            Assert.Equal("a@b.c", (string)body["email"]);
            Assert.Equal("secret123", (string)body["password"]);
            Assert.Null(handler.Authorization);
            Assert.Equal("tok", response.AccessToken);
            Assert.Equal(900, response.ExpiresIn);
            Assert.Equal("Ann", response.User.DisplayName);
        }

        [Fact]
        public async Task GetDocumentsSendsBearerTokenAndParsesSnakeCase()
        {
            var handler = new RecordingHandler(HttpStatusCode.OK,
                "{\"items\":[{\"id\":\"d1\",\"title\":\"Plan\",\"owner_id\":\"u1\",\"word_count\":3," +
                "\"version\":1,\"is_deleted\":false,\"created_at\":\"2026-01-02T03:04:05Z\"}]," +
                "\"total\":1,\"page\":1,\"size\":50,\"pages\":1}");
            var session = new SessionState(false);
            session.SetSession(new AuthResponse { AccessToken = "tok" });
            using var http = new HttpClient(handler);
            var client = new OtterWorksApiClient(StubSettings, session, http);

            DocumentListResponse result = await client.GetDocumentsAsync();

            Assert.Equal("GET", handler.Method);
            Assert.Equal("/api/v1/documents?page=1&size=50", handler.Path);
            Assert.Equal("Bearer tok", handler.Authorization);
            Document doc = Assert.Single(result.Items);
            Assert.Equal("Plan", doc.Title);
            Assert.Equal("u1", doc.OwnerId);
            Assert.Equal(3, doc.WordCount);
            Assert.Equal(new DateTimeOffset(2026, 1, 2, 3, 4, 5, TimeSpan.Zero), doc.CreatedAt);
        }

        [Fact]
        public async Task CreateDocumentPostsTitleWithBearerToken()
        {
            var handler = new RecordingHandler(HttpStatusCode.Created, "{\"id\":\"d2\",\"title\":\"Notes\"}");
            var session = new SessionState(false);
            session.SetSession(new AuthResponse { AccessToken = "tok" });
            using var http = new HttpClient(handler);
            var client = new OtterWorksApiClient(StubSettings, session, http);

            Document created = await client.CreateDocumentAsync("Notes");

            Assert.Equal("POST", handler.Method);
            Assert.Equal("/api/v1/documents", handler.Path);
            Assert.Equal("Bearer tok", handler.Authorization);
            Assert.Equal("Notes", (string)JObject.Parse(handler.Body)["title"]);
            Assert.Equal("d2", created.Id);
        }

        [Fact]
        public async Task ErrorResponseSurfacesServerMessage()
        {
            using var http = new HttpClient(new RecordingHandler(
                HttpStatusCode.Unauthorized, "{\"error\":\"Unauthorized\",\"message\":\"Invalid credentials\"}"));
            var client = new OtterWorksApiClient(StubSettings, new SessionState(false), http);

            ApiException ex = await Assert.ThrowsAsync<ApiException>(() => client.LoginAsync("a@b.c", "bad"));

            Assert.Equal(HttpStatusCode.Unauthorized, ex.StatusCode);
            Assert.Equal("Invalid credentials", ex.Message);
        }

        [Fact]
        public async Task UnreachableBackendPreservesTheExactLegacyMessage()
        {
            using var socket = new Socket(AddressFamily.InterNetwork, SocketType.Stream, ProtocolType.Tcp);
            socket.Bind(new IPEndPoint(IPAddress.Loopback, 0));
            var settings = new AppSettings { ApiBaseUrl = $"http://{socket.LocalEndPoint}/api/v1" };
            var client = new OtterWorksApiClient(settings, new SessionState(false));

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

        [Theory]
        [InlineData(null, "http://localhost:8080/api/v1", false)]
        [InlineData(
            "{\"apiBaseUrl\":\"https://gateway.example.test/api/v1\",\"persistTokens\":true}",
            "https://gateway.example.test/api/v1", true)]
        public void SettingsLoadConfiguredGatewayOrFallBackToLocalGateway(
            string configJson, string expectedBaseUrl, bool expectedPersistTokens)
        {
            string directory = Path.Combine(Path.GetTempPath(), $"otterworks-settings-{Guid.NewGuid():N}");
            Directory.CreateDirectory(directory);
            try
            {
                if (configJson != null)
                {
                    File.WriteAllText(Path.Combine(directory, "appsettings.json"), configJson);
                }

                AppSettings settings = AppSettings.LoadFromDirectory(directory);
                Assert.Equal(expectedBaseUrl, settings.ApiBaseUrl);
                Assert.Equal(expectedPersistTokens, settings.PersistTokens);
            }
            finally
            {
                Directory.Delete(directory, recursive: true);
            }
        }

        [Theory]
        [InlineData("http://localhost:8080")]
        [InlineData("http://localhost:8080/")]
        [InlineData("http://localhost:8080/api/v1")]
        [InlineData("http://localhost:8080/api/v1/")]
        public void LiveGatewayUrlAcceptsRootOrVersionedBase(string url)
        {
            Assert.Equal("http://localhost:8080/api/v1", LiveGatewayApiBaseUrl(url));
        }

        /// <summary>
        /// Runs register → create → list → login against a real gateway when
        /// OTTERWORKS_API_BASE_URL is set (e.g. http://localhost:8080).
        /// </summary>
        [Fact]
        public async Task EndToEndAgainstLiveGateway()
        {
            string baseUrl = Environment.GetEnvironmentVariable("OTTERWORKS_API_BASE_URL");
            Assert.SkipWhen(string.IsNullOrEmpty(baseUrl), "OTTERWORKS_API_BASE_URL is not set");

            var settings = new AppSettings { ApiBaseUrl = LiveGatewayApiBaseUrl(baseUrl) };
            var session = new SessionState(false);
            var client = new OtterWorksApiClient(settings, session);
            string email = $"desktop-{Guid.NewGuid():N}@example.com";
            string password = $"Ow1!{Guid.NewGuid():N}";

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

        private static string LiveGatewayApiBaseUrl(string url)
        {
            const string apiPath = "/api/v1";
            string baseUrl = url.TrimEnd('/');
            return baseUrl.EndsWith(apiPath, StringComparison.Ordinal) ? baseUrl : baseUrl + apiPath;
        }

        private static AppSettings StubSettings => new AppSettings { ApiBaseUrl = "http://127.0.0.1/api/v1/" };

        private sealed class RecordingHandler : HttpMessageHandler
        {
            private readonly HttpStatusCode _status;
            private readonly string _responseJson;

            public RecordingHandler(HttpStatusCode status, string responseJson)
            {
                _status = status;
                _responseJson = responseJson;
            }

            public string Method { get; private set; }

            public string Path { get; private set; }

            public string Authorization { get; private set; }

            public string Body { get; private set; }

            protected override async Task<HttpResponseMessage> SendAsync(
                HttpRequestMessage request, CancellationToken cancellationToken)
            {
                Method = request.Method.Method;
                Path = request.RequestUri.PathAndQuery;
                Authorization = request.Headers.Authorization?.ToString();
                Body = request.Content == null ? null : await request.Content.ReadAsStringAsync().ConfigureAwait(false);
                return new HttpResponseMessage(_status)
                {
                    Content = new StringContent(_responseJson, Encoding.UTF8, "application/json")
                };
            }
        }
    }
}
