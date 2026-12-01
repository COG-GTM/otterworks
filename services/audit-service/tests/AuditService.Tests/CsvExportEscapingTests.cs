using OtterWorks.AuditService.Services;

namespace AuditService.Tests;

public class CsvExportEscapingTests
{
    [Theory]
    [InlineData("=HYPERLINK(\"http://evil\")", "'=HYPERLINK(\"\"http://evil\"\")")]
    [InlineData("+1+1", "'+1+1")]
    [InlineData("-2", "'-2")]
    [InlineData("@SUM(A1)", "'@SUM(A1)")]
    [InlineData("\tcmd", "'\tcmd")]
    [InlineData("file.read", "file.read")]
    [InlineData("say \"hi\"", "say \"\"hi\"\"")]
    [InlineData(null, "")]
    public void Esc_NeutralisesFormulasAndDoublesQuotes(string? input, string expected) =>
        Assert.Equal(expected, S3AuditArchiver.Esc(input));
}
