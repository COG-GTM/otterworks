using System;
using System.Linq;
using System.Net;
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
        public async Task RegisterPostsCamelCaseBodyWithoutAuth()
        {
            using var server = new StubServer().Respond("POST", "/auth/register", 201, Payloads.Auth);
            var session = AuthenticatedSession();
            var client = new OtterWorksApiClient(server.Settings, session);

            AuthResponse response = await client.RegisterAsync("Olive Otter", "otter@example.com", "s3cret-pass");

            RecordedRequest request = Assert.Single(server.Requests);
            Assert.Equal("POST", request.Method);
            Assert.Equal("/api/v1/auth/register", request.PathAndQuery);
            Assert.StartsWith("application/json", request.ContentType);
            Assert.Null(request.Authorization);
            JObject body = JObject.Parse(request.Body);
            Assert.Equal(new[] { "displayName", "email", "password" }, body.Properties().Select(p => p.Name));
            Assert.Equal("Olive Otter", (string)body["displayName"]);
            Assert.Equal("access-1", response.AccessToken);
            Assert.Equal("Olive Otter", response.User.DisplayName);
        }

        [Fact]
        public async Task LoginPostsCredentialsAndParsesAuthResponse()
        {
            using var server = new StubServer().Respond("POST", "/auth/login", 200, Payloads.Auth);
            var client = new OtterWorksApiClient(server.Settings, new SessionState(false));

            AuthResponse response = await client.LoginAsync("otter@example.com", "s3cret-pass");

            RecordedRequest request = Assert.Single(server.Requests);
            Assert.Equal("/api/v1/auth/login", request.PathAndQuery);
            Assert.Null(request.Authorization);
            JObject body = JObject.Parse(request.Body);
            Assert.Equal("otter@example.com", (string)body["email"]);
            Assert.Equal("s3cret-pass", (string)body["password"]);
            Assert.Equal("refresh-1", response.RefreshToken);
            Assert.Equal("Bearer", response.TokenType);
            Assert.Equal(900, response.ExpiresIn);
            Assert.Equal("u-1", response.User.Id);
        }

        [Fact]
        public async Task GetDocumentsSendsBearerTokenAndPaging()
        {
            using var server = new StubServer().Respond("GET", "/documents", 200, Payloads.TwoDocuments);
            var client = new OtterWorksApiClient(server.Settings, AuthenticatedSession());

            DocumentListResponse result = await client.GetDocumentsAsync(page: 2, size: 10);

            RecordedRequest request = Assert.Single(server.Requests);
            Assert.Equal("GET", request.Method);
            Assert.Equal("/api/v1/documents?page=2&size=10", request.PathAndQuery);
            Assert.Equal("Bearer access-1", request.Authorization);
            Assert.Equal(2, result.Items.Count);
        }

        [Fact]
        public async Task GetDocumentsWithoutSessionSendsNoAuthorization()
        {
            using var server = new StubServer().Respond("GET", "/documents", 200, Payloads.EmptyDocuments);
            var client = new OtterWorksApiClient(server.Settings, new SessionState(false));

            await client.GetDocumentsAsync();

            Assert.Null(Assert.Single(server.Requests).Authorization);
        }

        [Fact]
        public async Task CreateDocumentPostsTitleWithBearerToken()
        {
            using var server = new StubServer().Respond("POST", "/documents", 201, "{\"id\":\"d-9\",\"title\":\"Q3 plan\"}");
            var client = new OtterWorksApiClient(server.Settings, AuthenticatedSession());

            Document created = await client.CreateDocumentAsync("Q3 plan");

            RecordedRequest request = Assert.Single(server.Requests);
            Assert.Equal("/api/v1/documents", request.PathAndQuery);
            Assert.Equal("Bearer access-1", request.Authorization);
            Assert.Equal("{\"title\":\"Q3 plan\"}", request.Body);
            Assert.Equal("d-9", created.Id);
        }

        [Fact]
        public async Task GetFilesUsesSnakeCasePageSize()
        {
            using var server = new StubServer().Respond("GET", "/files", 200,
                "{\"files\":[{\"id\":\"f-1\",\"name\":\"logo.png\",\"size\":2048,\"content_type\":\"image/png\"}]," +
                "\"total\":1,\"page\":1,\"page_size\":50}");
            var client = new OtterWorksApiClient(server.Settings, AuthenticatedSession());

            FileListResponse result = await client.GetFilesAsync();

            RecordedRequest request = Assert.Single(server.Requests);
            Assert.Equal("/api/v1/files?page=1&page_size=50", request.PathAndQuery);
            Assert.Equal("Bearer access-1", request.Authorization);
            FileItem file = Assert.Single(result.Files);
            Assert.Equal("logo.png", file.Name);
            Assert.Equal(2048, file.Size);
            Assert.Equal(50, result.PageSize);
        }

        [Fact]
        public async Task TrailingSlashInBaseUrlIsIgnored()
        {
            using var server = new StubServer().Respond("GET", "/documents", 200, Payloads.EmptyDocuments);
            var settings = new AppSettings { ApiBaseUrl = server.BaseUrl + "/" };
            var client = new OtterWorksApiClient(settings, AuthenticatedSession());

            await client.GetDocumentsAsync();

            Assert.Equal("/api/v1/documents?page=1&size=50", Assert.Single(server.Requests).PathAndQuery);
        }

        [Theory]
        [InlineData("{\"message\":\"Invalid credentials\"}", "Invalid credentials")]
        [InlineData("{\"error\":\"Email already registered\"}", "Email already registered")]
        [InlineData("{\"detail\":\"Not authenticated\"}", "Not authenticated")]
        [InlineData("{\"message\":null,\"error\":\"Bad token\"}", "Bad token")]
        [InlineData("upstream connect error", "upstream connect error")]
        [InlineData("{\"status\":401}", "{\"status\":401}")]
        public async Task ErrorBodyBecomesExceptionMessage(string body, string expected)
        {
            using var server = new StubServer().Respond("POST", "/auth/login", 401, body);
            var client = new OtterWorksApiClient(server.Settings, new SessionState(false));

            ApiException ex = await Assert.ThrowsAsync<ApiException>(() => client.LoginAsync("a@example.com", "bad"));

            Assert.Equal(HttpStatusCode.Unauthorized, ex.StatusCode);
            Assert.Equal(expected, ex.Message);
        }

        [Fact]
        public async Task EmptyErrorBodyReportsStatusCode()
        {
            using var server = new StubServer().Respond("GET", "/documents", 503, "");
            var client = new OtterWorksApiClient(server.Settings, AuthenticatedSession());

            ApiException ex = await Assert.ThrowsAsync<ApiException>(() => client.GetDocumentsAsync());

            Assert.Equal(HttpStatusCode.ServiceUnavailable, ex.StatusCode);
            Assert.Equal("Request failed with status 503 (ServiceUnavailable).", ex.Message);
        }

        [Fact]
        public async Task EmptySuccessBodyReturnsNull()
        {
            using var server = new StubServer().Respond("POST", "/auth/login", 200, "");
            var client = new OtterWorksApiClient(server.Settings, new SessionState(false));

            Assert.Null(await client.LoginAsync("a@example.com", "s3cret-pass"));
        }

        [Fact]
        public async Task NonJsonSuccessBodyRaisesApiException()
        {
            using var server = new StubServer().Respond("GET", "/documents", 200, "<html>gateway</html>");
            var client = new OtterWorksApiClient(server.Settings, AuthenticatedSession());

            ApiException ex = await Assert.ThrowsAsync<ApiException>(() => client.GetDocumentsAsync());

            Assert.Equal(HttpStatusCode.OK, ex.StatusCode);
            Assert.Equal("The OtterWorks backend returned an unexpected (non-JSON) response.", ex.Message);
        }

        [Fact]
        public async Task UnreachableBackendRaisesFriendlyError()
        {
            var settings = new AppSettings { ApiBaseUrl = $"http://127.0.0.1:{StubServer.FreePort()}/api/v1" };
            var client = new OtterWorksApiClient(settings, new SessionState(false));

            ApiException ex = await Assert.ThrowsAsync<ApiException>(() => client.GetFilesAsync());

            Assert.Equal((HttpStatusCode)0, ex.StatusCode);
            Assert.StartsWith("Could not reach the OtterWorks backend.", ex.Message);
        }

        [Fact]
        public async Task LoopbackBaseUrlBypassesConfiguredProxy()
        {
            // .NET 10 (unlike .NET Framework 4.8) sends loopback traffic through HTTP_PROXY.
            using var server = new StubServer().Respond("GET", "/documents", 200, Payloads.EmptyDocuments);
            var deadProxy = new WebProxy($"http://127.0.0.1:{StubServer.FreePort()}") { BypassProxyOnLocal = false };
            IWebProxy original = System.Net.Http.HttpClient.DefaultProxy;
            System.Net.Http.HttpClient.DefaultProxy = deadProxy;
            try
            {
                var client = new OtterWorksApiClient(server.Settings, AuthenticatedSession());

                await client.GetDocumentsAsync();
            }
            finally
            {
                System.Net.Http.HttpClient.DefaultProxy = original;
            }

            Assert.Single(server.Requests);
        }

        [Fact]
        public void ConstructorRejectsNullArguments()
        {
            Assert.Throws<ArgumentNullException>(() => new OtterWorksApiClient(null, new SessionState(false)));
            Assert.Throws<ArgumentNullException>(() => new OtterWorksApiClient(new AppSettings(), null));
        }

        private static SessionState AuthenticatedSession()
        {
            var session = new SessionState(false);
            session.SetSession(new AuthResponse { AccessToken = "access-1" });
            return session;
        }
    }
}
