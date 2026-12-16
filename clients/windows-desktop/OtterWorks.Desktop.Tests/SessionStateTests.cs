using System;
using OtterWorks.Desktop.Models;
using OtterWorks.Desktop.Services;
using Xunit;

namespace OtterWorks.Desktop.Tests
{
    /// <summary>The in-memory session; DPAPI persistence is covered by the Windows-only tests.</summary>
    public class SessionStateTests
    {
        [Fact]
        public void NewSessionIsAnonymous()
        {
            var session = new SessionState(false);

            Assert.False(session.IsAuthenticated);
            Assert.Null(session.AccessToken);
            Assert.Null(session.User);
        }

        [Fact]
        public void SetSessionStoresTokensAndUser()
        {
            var session = new SessionState(false);
            var user = new AuthUser { Id = "u-1", Email = "otter@example.com" };

            session.SetSession(new AuthResponse { AccessToken = "a", RefreshToken = "r", User = user });

            Assert.True(session.IsAuthenticated);
            Assert.Equal("a", session.AccessToken);
            Assert.Equal("r", session.RefreshToken);
            Assert.Same(user, session.User);
        }

        [Fact]
        public void EmptyAccessTokenIsNotAuthenticated()
        {
            var session = new SessionState(false);

            session.SetSession(new AuthResponse { AccessToken = "" });

            Assert.False(session.IsAuthenticated);
        }

        [Fact]
        public void ClearForgetsEverything()
        {
            var session = new SessionState(false);
            session.SetSession(new AuthResponse { AccessToken = "a", RefreshToken = "r", User = new AuthUser() });

            session.Clear();

            Assert.False(session.IsAuthenticated);
            Assert.Null(session.RefreshToken);
            Assert.Null(session.User);
        }

        [Fact]
        public void NonPersistentSessionNeverRestores()
        {
            Assert.False(new SessionState(false).TryRestore());
        }

        [Fact]
        public void SetSessionRejectsNull()
        {
            Assert.Throws<ArgumentNullException>(() => new SessionState(false).SetSession(null));
        }
    }
}
