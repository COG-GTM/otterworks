using System;
using System.Linq;
using System.Net;
using System.Threading.Tasks;
using OtterWorks.Desktop.Models;
using OtterWorks.Desktop.Services;
using Xunit;

namespace OtterWorks.Desktop.Tests
{
    /// <summary>
    /// Runs the desktop client's flows against a real gateway when OTTERWORKS_API_BASE_URL is set
    /// (e.g. http://localhost:8080/api/v1 for the docker-compose stack); skipped otherwise.
    /// </summary>
    public class LiveGatewayTests
    {
        private static readonly string BaseUrl = Environment.GetEnvironmentVariable("OTTERWORKS_API_BASE_URL");

        [Fact]
        public async Task RegisterCreateLogoutLoginAndList()
        {
            Assert.SkipWhen(string.IsNullOrEmpty(BaseUrl), "OTTERWORKS_API_BASE_URL is not set");

            var session = new SessionState(false);
            var client = new OtterWorksApiClient(new AppSettings { ApiBaseUrl = BaseUrl }, session);
            string email = $"desktop-tests-{Guid.NewGuid():N}@example.com";
            const string password = "Desktop-tests-1";

            AuthResponse registered = await client.RegisterAsync("Desktop Tests", email, password);
            Assert.False(string.IsNullOrEmpty(registered.AccessToken));
            Assert.Equal(email, registered.User.Email);
            session.SetSession(registered);

            string title = $"Desktop test {Guid.NewGuid():N}";
            Document created = await client.CreateDocumentAsync(title);
            Assert.Equal(title, created.Title);
            Assert.False(string.IsNullOrEmpty(created.Id));

            session.Clear();
            ApiException anonymous = await Assert.ThrowsAsync<ApiException>(() => client.GetDocumentsAsync());
            Assert.Equal(HttpStatusCode.Unauthorized, anonymous.StatusCode);

            session.SetSession(await client.LoginAsync(email, password));
            DocumentListResponse documents = await client.GetDocumentsAsync();
            Assert.Contains(documents.Items, d => d.Id == created.Id && d.Title == title);

            FileListResponse files = await client.GetFilesAsync();
            Assert.NotNull(files.Files);
        }

        [Fact]
        public async Task WrongPasswordShowsGatewayError()
        {
            Assert.SkipWhen(string.IsNullOrEmpty(BaseUrl), "OTTERWORKS_API_BASE_URL is not set");

            var client = new OtterWorksApiClient(new AppSettings { ApiBaseUrl = BaseUrl }, new SessionState(false));

            ApiException ex = await Assert.ThrowsAsync<ApiException>(
                () => client.LoginAsync($"nobody-{Guid.NewGuid():N}@example.com", "Wrong-password-1"));

            // auth-service answers 400 "Invalid credentials"; the app must show the message, not the JSON.
            Assert.InRange((int)ex.StatusCode, 400, 401);
            Assert.Equal("Invalid credentials", ex.Message);
        }
    }
}
