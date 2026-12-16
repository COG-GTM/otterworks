using System;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using OtterWorks.Desktop.Models;
using Xunit;

namespace OtterWorks.Desktop.Tests
{
    /// <summary>Auth payloads are camelCase; document and file payloads are snake_case.</summary>
    public class ModelSerializationTests
    {
        [Fact]
        public void DocumentListParsesSnakeCaseFields()
        {
            DocumentListResponse list = JsonConvert.DeserializeObject<DocumentListResponse>(Payloads.TwoDocuments);

            Assert.Equal(2, list.Total);
            Assert.Equal(1, list.Page);
            Assert.Equal(50, list.Size);
            Assert.Equal(1, list.Pages);
            Document doc = list.Items[0];
            Assert.Equal("d-1", doc.Id);
            Assert.Equal("Roadmap", doc.Title);
            Assert.Equal("text/plain", doc.ContentType);
            Assert.Equal("u-1", doc.OwnerId);
            Assert.Null(doc.FolderId);
            Assert.False(doc.IsDeleted);
            Assert.Equal(12, doc.WordCount);
            Assert.Equal(3, doc.Version);
            Assert.Equal(new DateTimeOffset(2026, 1, 2, 3, 4, 5, TimeSpan.Zero), doc.CreatedAt);
            Assert.Equal(new DateTimeOffset(2026, 1, 3, 0, 0, 0, TimeSpan.FromHours(2)), doc.UpdatedAt);
        }

        [Fact]
        public void DocumentWithMissingOptionalFieldsUsesDefaults()
        {
            Document doc = JsonConvert.DeserializeObject<DocumentListResponse>(Payloads.TwoDocuments).Items[1];

            Assert.Equal("Notes", doc.Title);
            Assert.Null(doc.Content);
            Assert.Null(doc.CreatedAt);
            Assert.Equal(0, doc.WordCount);
        }

        [Fact]
        public void ListsDefaultToEmptyWhenAbsent()
        {
            Assert.Empty(JsonConvert.DeserializeObject<DocumentListResponse>("{\"total\":0}").Items);
            Assert.Empty(JsonConvert.DeserializeObject<FileListResponse>("{\"total\":0}").Files);
        }

        [Fact]
        public void FileWithNullSizeParses()
        {
            FileListResponse list = JsonConvert.DeserializeObject<FileListResponse>(
                "{\"files\":[{\"id\":\"f-1\",\"name\":\"a.txt\",\"size\":null,\"created_at\":\"2026-05-06T07:08:09Z\"}]," +
                "\"total\":1,\"page\":1,\"page_size\":20}");

            FileItem file = Assert.Single(list.Files);
            Assert.Null(file.Size);
            Assert.Equal(new DateTimeOffset(2026, 5, 6, 7, 8, 9, TimeSpan.Zero), file.CreatedAt);
            Assert.Equal(20, list.PageSize);
        }

        [Fact]
        public void AuthResponseParsesCamelCaseFields()
        {
            AuthResponse auth = JsonConvert.DeserializeObject<AuthResponse>(Payloads.Auth);

            Assert.Equal("access-1", auth.AccessToken);
            Assert.Equal("refresh-1", auth.RefreshToken);
            Assert.Equal("Bearer", auth.TokenType);
            Assert.Equal(900, auth.ExpiresIn);
            Assert.Equal("otter@example.com", auth.User.Email);
            Assert.Equal("Olive Otter", auth.User.DisplayName);
        }

        [Fact]
        public void RequestsSerializeWithGatewayPropertyNames()
        {
            JObject register = JObject.FromObject(new RegisterRequest { DisplayName = "D", Email = "e", Password = "p" });
            JObject login = JObject.FromObject(new LoginRequest { Email = "e", Password = "p" });
            JObject create = JObject.FromObject(new CreateDocumentRequest { Title = "t" });

            Assert.Equal("{\"displayName\":\"D\",\"email\":\"e\",\"password\":\"p\"}", register.ToString(Formatting.None));
            Assert.Equal("{\"email\":\"e\",\"password\":\"p\"}", login.ToString(Formatting.None));
            Assert.Equal("{\"title\":\"t\"}", create.ToString(Formatting.None));
        }
    }
}
