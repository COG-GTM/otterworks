using System;
using System.IO;
using System.Text;
using OtterWorks.Desktop.Models;
using OtterWorks.Desktop.Services;
using Xunit;

namespace OtterWorks.Desktop.Tests.Windows
{
    /// <summary>
    /// DPAPI-backed persistence (<c>persistTokens: true</c>). SessionState always uses
    /// %APPDATA%\OtterWorks\session.dat, so any real session there is set aside and put back.
    /// </summary>
    [Collection(nameof(SessionFile))]
    public class SessionPersistenceTests : IDisposable
    {
        private static readonly string StorePath = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "OtterWorks", "session.dat");

        private readonly byte[] _original;

        public SessionPersistenceTests()
        {
            Directory.CreateDirectory(Path.GetDirectoryName(StorePath));
            _original = File.Exists(StorePath) ? File.ReadAllBytes(StorePath) : null;
            File.Delete(StorePath);
        }

        public void Dispose()
        {
            if (_original == null)
            {
                File.Delete(StorePath);
            }
            else
            {
                File.WriteAllBytes(StorePath, _original);
            }
        }

        [Fact]
        public void SessionRoundTripsThroughEncryptedFile()
        {
            new SessionState(true).SetSession(new AuthResponse
            {
                AccessToken = "access-token-value",
                RefreshToken = "refresh-token-value",
                User = new AuthUser { Id = "u-1", Email = "otter@example.com", DisplayName = "Olive Otter" },
            });

            string raw = Encoding.UTF8.GetString(File.ReadAllBytes(StorePath));
            Assert.DoesNotContain("access-token-value", raw);
            Assert.DoesNotContain("otter@example.com", raw);

            var restored = new SessionState(true);
            Assert.True(restored.TryRestore());
            Assert.True(restored.IsAuthenticated);
            Assert.Equal("access-token-value", restored.AccessToken);
            Assert.Equal("refresh-token-value", restored.RefreshToken);
            Assert.Equal("Olive Otter", restored.User.DisplayName);
        }

        [Fact]
        public void ClearDeletesPersistedSession()
        {
            var session = new SessionState(true);
            session.SetSession(new AuthResponse { AccessToken = "a" });
            Assert.True(File.Exists(StorePath));

            session.Clear();

            Assert.False(File.Exists(StorePath));
            Assert.False(new SessionState(true).TryRestore());
        }

        [Fact]
        public void CorruptFileIsDiscarded()
        {
            File.WriteAllBytes(StorePath, new byte[] { 1, 2, 3, 4 });

            var session = new SessionState(true);

            Assert.False(session.TryRestore());
            Assert.False(session.IsAuthenticated);
            Assert.False(File.Exists(StorePath));
        }

        [Fact]
        public void NonPersistentSessionWritesNothing()
        {
            new SessionState(false).SetSession(new AuthResponse { AccessToken = "a" });

            Assert.False(File.Exists(StorePath));
        }
    }

    [CollectionDefinition(nameof(SessionFile), DisableParallelization = true)]
    public class SessionFile
    {
    }
}
