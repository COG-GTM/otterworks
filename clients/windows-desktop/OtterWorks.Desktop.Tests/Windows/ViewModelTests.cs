using System;
using System.Diagnostics;
using System.Linq;
using System.Threading.Tasks;
using System.Windows.Input;
using Newtonsoft.Json.Linq;
using OtterWorks.Desktop.Services;
using OtterWorks.Desktop.ViewModels;
using Xunit;

namespace OtterWorks.Desktop.Tests.Windows
{
    /// <summary>The login → documents → logout navigation, driven through the view models' commands.</summary>
    public class ViewModelTests
    {
        [Fact]
        public void AnonymousStartShowsLogin()
        {
            using var server = new StubServer();
            MainViewModel main = NewMain(server, new SessionState(false));

            Assert.IsType<LoginViewModel>(main.CurrentViewModel);
            Assert.False(main.IsAuthenticated);
            Assert.Empty(server.Requests);
        }

        [Fact]
        public async Task AuthenticatedStartShowsDocuments()
        {
            using var server = new StubServer().Respond("GET", "/documents", 200, Payloads.TwoDocuments);
            var session = new SessionState(false);
            session.SetSession(Newtonsoft.Json.JsonConvert.DeserializeObject<Models.AuthResponse>(Payloads.Auth));

            MainViewModel main = NewMain(server, session);

            var documents = Assert.IsType<DocumentsViewModel>(main.CurrentViewModel);
            await Eventually(() => documents.Documents.Count == 2 && !documents.IsBusy);
            Assert.Equal("Olive Otter", documents.UserName);
            Assert.Equal("2 document(s).", documents.StatusMessage);
            Assert.False(documents.IsEmpty);
        }

        [Fact]
        public async Task LoginNavigatesToDocuments()
        {
            using var server = new StubServer()
                .Respond("POST", "/auth/login", 200, Payloads.Auth)
                .Respond("GET", "/documents", 200, Payloads.EmptyDocuments);
            var session = new SessionState(false);
            MainViewModel main = NewMain(server, session);
            var login = (LoginViewModel)main.CurrentViewModel;

            Assert.False(login.LoginCommand.CanExecute(null));
            login.Email = "  otter@example.com ";
            Assert.False(login.LoginCommand.CanExecute(null));
            login.Password = "s3cret-pass";
            Assert.True(login.LoginCommand.CanExecute(null));

            login.LoginCommand.Execute(null);

            await Eventually(() => main.CurrentViewModel is DocumentsViewModel);
            Assert.Equal("access-1", session.AccessToken);
            Assert.Equal("Olive Otter", main.CurrentUserName);
            Assert.Equal("otter@example.com", (string)JObject.Parse(server.Requests.First().Body)["email"]);
            var documents = (DocumentsViewModel)main.CurrentViewModel;
            await Eventually(() => documents.IsEmpty);
            Assert.Equal("Bearer access-1", server.Requests.Last().Authorization);
        }

        [Fact]
        public async Task LoginErrorStaysOnLoginWithServerMessage()
        {
            using var server = new StubServer().Respond("POST", "/auth/login", 401, "{\"message\":\"Invalid email or password\"}");
            var session = new SessionState(false);
            MainViewModel main = NewMain(server, session);
            var login = (LoginViewModel)main.CurrentViewModel;
            login.Email = "otter@example.com";
            login.Password = "wrong-pass";

            login.LoginCommand.Execute(null);

            await Eventually(() => login.ErrorMessage != null && !login.IsBusy);
            Assert.Equal("Invalid email or password", login.ErrorMessage);
            Assert.Same(login, main.CurrentViewModel);
            Assert.False(session.IsAuthenticated);
        }

        [Fact]
        public async Task LoginWithoutTokenInResponseShowsEmptyResponseError()
        {
            using var server = new StubServer().Respond("POST", "/auth/login", 200, "{\"error\":\"Invalid credentials\"}");
            MainViewModel main = NewMain(server, new SessionState(false));
            var login = (LoginViewModel)main.CurrentViewModel;
            login.Email = "otter@example.com";
            login.Password = "s3cret-pass";

            login.LoginCommand.Execute(null);

            await Eventually(() => login.ErrorMessage != null);
            Assert.Equal("Login succeeded but the server returned an empty response.", login.ErrorMessage);
            Assert.IsType<LoginViewModel>(main.CurrentViewModel);
        }

        [Fact]
        public async Task RegisterRejectsShortPasswordWithoutCallingServer()
        {
            using var server = new StubServer();
            MainViewModel main = NewMain(server, new SessionState(false));
            ((LoginViewModel)main.CurrentViewModel).GoToRegisterCommand.Execute(null);
            var register = Assert.IsType<RegisterViewModel>(main.CurrentViewModel);
            register.DisplayName = "Olive Otter";
            register.Email = "otter@example.com";
            register.Password = "short";

            register.RegisterCommand.Execute(null);

            await Eventually(() => register.ErrorMessage != null);
            Assert.Equal("Password must be at least 8 characters.", register.ErrorMessage);
            Assert.Empty(server.Requests);
        }

        [Fact]
        public async Task RegisterNavigatesToDocuments()
        {
            using var server = new StubServer()
                .Respond("POST", "/auth/register", 201, Payloads.Auth)
                .Respond("GET", "/documents", 200, Payloads.EmptyDocuments);
            var session = new SessionState(false);
            MainViewModel main = NewMain(server, session);
            main.ShowRegister();
            var register = (RegisterViewModel)main.CurrentViewModel;
            Assert.False(register.RegisterCommand.CanExecute(null));
            register.DisplayName = " Olive Otter ";
            register.Email = "otter@example.com";
            register.Password = "s3cret-pass";

            register.RegisterCommand.Execute(null);

            await Eventually(() => main.CurrentViewModel is DocumentsViewModel);
            Assert.True(session.IsAuthenticated);
            Assert.Equal("Olive Otter", (string)JObject.Parse(server.Requests.First().Body)["displayName"]);

            register.GoToLoginCommand.Execute(null);
            Assert.IsType<LoginViewModel>(main.CurrentViewModel);
        }

        [Fact]
        public async Task CreateDocumentPostsTrimmedTitleAndReloads()
        {
            using var server = new StubServer()
                .Respond("GET", "/documents", 200, Payloads.EmptyDocuments)
                .Respond("POST", "/documents", 201, "{\"id\":\"d-3\",\"title\":\"Launch plan\"}");
            DocumentsViewModel documents = await SignedInDocuments(server);

            Assert.False(documents.CreateCommand.CanExecute(null));
            documents.NewTitle = "  Launch plan  ";
            Assert.True(documents.CreateCommand.CanExecute(null));
            server.Respond("GET", "/documents", 200,
                "{\"items\":[{\"id\":\"d-3\",\"title\":\"Launch plan\"}],\"total\":1,\"page\":1,\"size\":50,\"pages\":1}");

            documents.CreateCommand.Execute(null);

            await Eventually(() => documents.Documents.Count == 1 && !documents.IsBusy);
            Assert.Equal("{\"title\":\"Launch plan\"}", server.Requests.Single(r => r.Method == "POST").Body);
            Assert.Equal(string.Empty, documents.NewTitle);
            Assert.Equal("Launch plan", documents.Documents[0].Title);
            Assert.Null(documents.ErrorMessage);
        }

        [Fact]
        public async Task DocumentLoadErrorIsShown()
        {
            using var server = new StubServer().Respond("GET", "/documents", 502, "{\"error\":\"document-service unavailable\"}");

            DocumentsViewModel documents = await SignedInDocuments(server);

            await Eventually(() => documents.ErrorMessage != null);
            Assert.Equal("document-service unavailable", documents.ErrorMessage);
            Assert.Empty(documents.Documents);
        }

        [Fact]
        public async Task LoadFilesFillsFileList()
        {
            using var server = new StubServer()
                .Respond("GET", "/documents", 200, Payloads.EmptyDocuments)
                .Respond("GET", "/files", 200,
                    "{\"files\":[{\"id\":\"f-1\",\"name\":\"logo.png\",\"size\":2048}],\"total\":1,\"page\":1,\"page_size\":50}");
            DocumentsViewModel documents = await SignedInDocuments(server);

            documents.LoadFilesCommand.Execute(null);

            await Eventually(() => documents.Files.Count == 1 && !documents.IsBusy);
            Assert.Equal("logo.png", documents.Files[0].Name);
            Assert.Equal("1 file(s).", documents.StatusMessage);
        }

        [Fact]
        public async Task LogoutClearsSessionAndReturnsToLogin()
        {
            using var server = new StubServer().Respond("GET", "/documents", 200, Payloads.EmptyDocuments);
            var session = new SessionState(false);
            session.SetSession(Newtonsoft.Json.JsonConvert.DeserializeObject<Models.AuthResponse>(Payloads.Auth));
            MainViewModel main = NewMain(server, session);
            var documents = (DocumentsViewModel)main.CurrentViewModel;
            await Eventually(() => !documents.IsBusy && documents.IsEmpty);

            documents.LogoutCommand.Execute(null);

            Assert.IsType<LoginViewModel>(main.CurrentViewModel);
            Assert.False(session.IsAuthenticated);
            Assert.Null(main.CurrentUserName);
        }

        private static MainViewModel NewMain(StubServer server, SessionState session) =>
            new MainViewModel(new OtterWorksApiClient(server.Settings, session), session);

        private static async Task<DocumentsViewModel> SignedInDocuments(StubServer server)
        {
            var session = new SessionState(false);
            session.SetSession(Newtonsoft.Json.JsonConvert.DeserializeObject<Models.AuthResponse>(Payloads.Auth));
            var documents = (DocumentsViewModel)NewMain(server, session).CurrentViewModel;
            await Eventually(() => !documents.IsBusy);
            return documents;
        }

        private static async Task Eventually(Func<bool> condition)
        {
            var watch = Stopwatch.StartNew();
            while (!condition())
            {
                Assert.True(watch.Elapsed < TimeSpan.FromSeconds(10), "Timed out waiting for the view model.");
                await Task.Delay(20);
            }
        }
    }
}
