param(
    [Parameter(Mandatory)]
    [string] $OutputDirectory
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes

$directory = (Resolve-Path -LiteralPath $OutputDirectory).Path
$settingsPath = Join-Path $directory 'appsettings.json'
$settings = Get-Content -LiteralPath $settingsPath -Raw | ConvertFrom-Json
if ($settings.apiBaseUrl -cne 'http://localhost:8080/api/v1' -or
    $settings.persistTokens -isnot [bool] -or $settings.persistTokens) {
    throw "Unexpected default settings in $settingsPath."
}

$signInButton = [System.Windows.Automation.AndCondition]::new(
    [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::AutomationIdProperty, 'LoginSubmitButton'),
    [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::Button))

$exe = Join-Path $directory 'OtterWorks.Desktop.exe'
$app = Start-Process -FilePath $exe -WorkingDirectory $directory -PassThru
try {
    $timer = [System.Diagnostics.Stopwatch]::StartNew()
    while ($timer.Elapsed.TotalSeconds -lt 30) {
        $app.Refresh()
        if ($app.HasExited) {
            throw "$exe exited before showing sign-in (exit code $($app.ExitCode))."
        }

        if ($app.MainWindowHandle -ne [IntPtr]::Zero -and $app.MainWindowTitle -eq 'OtterWorks Desktop') {
            $window = [System.Windows.Automation.AutomationElement]::FromHandle($app.MainWindowHandle)
            $button = $window.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $signInButton)
            if ($null -ne $button -and -not $button.Current.IsOffscreen) {
                Write-Host "Verified default config and visible LoginSubmitButton: $directory"
                return
            }
        }
        Start-Sleep -Milliseconds 250
    }
    throw "$exe did not show a visible LoginSubmitButton within 30 seconds."
}
finally {
    if (-not $app.HasExited) {
        Stop-Process -InputObject $app
    }
    $app.Dispose()
}
