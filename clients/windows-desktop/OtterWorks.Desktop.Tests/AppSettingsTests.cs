using System;
using System.IO;
using OtterWorks.Desktop.Services;
using Xunit;

namespace OtterWorks.Desktop.Tests
{
    /// <summary>
    /// <see cref="AppSettings.Load"/> reads appsettings.json from <see cref="AppContext.BaseDirectory"/>,
    /// which is the test output folder, so these tests swap that file and run serially.
    /// </summary>
    [Collection(nameof(AppSettingsFile))]
    public class AppSettingsTests : IDisposable
    {
        private static readonly string SettingsPath = Path.Combine(AppContext.BaseDirectory, "appsettings.json");
        private readonly string _original;

        public AppSettingsTests()
        {
            _original = File.Exists(SettingsPath) ? File.ReadAllText(SettingsPath) : null;
        }

        public void Dispose()
        {
            if (_original == null)
            {
                File.Delete(SettingsPath);
            }
            else
            {
                File.WriteAllText(SettingsPath, _original);
            }
        }

        [Fact]
        public void ShippedSettingsPointAtLocalGatewayWithoutPersistence()
        {
            Assert.NotNull(_original);

            AppSettings settings = AppSettings.Load();

            Assert.Equal("http://localhost:8080/api/v1", settings.ApiBaseUrl);
            Assert.False(settings.PersistTokens);
        }

        [Fact]
        public void CustomSettingsAreLoaded()
        {
            File.WriteAllText(SettingsPath, "{\"apiBaseUrl\":\"https://api.example.test/api/v1\",\"persistTokens\":true}");

            AppSettings settings = AppSettings.Load();

            Assert.Equal("https://api.example.test/api/v1", settings.ApiBaseUrl);
            Assert.True(settings.PersistTokens);
        }

        [Theory]
        [InlineData(null)]
        [InlineData("{ not json")]
        [InlineData("{\"apiBaseUrl\":\"  \",\"persistTokens\":true}")]
        [InlineData("null")]
        public void MissingMalformedOrBlankSettingsFallBackToDefaults(string contents)
        {
            if (contents == null)
            {
                File.Delete(SettingsPath);
            }
            else
            {
                File.WriteAllText(SettingsPath, contents);
            }

            AppSettings settings = AppSettings.Load();

            Assert.Equal("http://localhost:8080/api/v1", settings.ApiBaseUrl);
            Assert.False(settings.PersistTokens);
        }
    }

    [CollectionDefinition(nameof(AppSettingsFile), DisableParallelization = true)]
    public class AppSettingsFile
    {
    }
}
