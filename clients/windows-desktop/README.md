# OtterWorks Desktop (Windows)

A native **Windows desktop client** for the OtterWorks platform, built with **C# and WPF**
using the **MVVM** pattern. It talks to the OtterWorks REST API through the API gateway using
`HttpClient`. It mirrors the core flow of the `frontend/web-app` React client.

The project is an **SDK-style** (`Microsoft.NET.Sdk`) WPF project that multi-targets
**.NET Framework 4.8** (`net48`) and **.NET 10** (`net10.0-windows`) from one source tree, with
NuGet `PackageReference`s (`Newtonsoft.Json`, plus `System.Security.Cryptography.ProtectedData`
for DPAPI on .NET 10).

## Features

- **Register** — display name, email, password → `POST /auth/register`
- **Login** — email, password → `POST /auth/login`, with a link between the two screens
- **Documents list** — `GET /documents` (Bearer token), with a friendly empty state
- **Create document** — a *New* box → `POST /documents { title }` → list refreshes
- **Files list** — `GET /files` (nice-to-have)
- **Logout** — clears the token and returns to the login screen

The JWT access token is held **in memory**. Optionally it can be persisted between runs,
encrypted with the Windows Data Protection API (**DPAPI**, per-user scope) — see
[Configuration](#configuration). Tokens are never written to disk in plaintext.

## Project layout

```
clients/windows-desktop/
├── OtterWorks.Desktop.sln
├── README.md
├── docs/screenshots/                 # verification screenshots (embedded below)
└── OtterWorks.Desktop/
    ├── OtterWorks.Desktop.csproj      # SDK-style WPF project: net48;net10.0-windows
    ├── app.config
    ├── appsettings.json               # configurable backend base URL
    ├── App.xaml(.cs)                  # DI-free composition root + navigation templates
    ├── Models/                        # Auth (camelCase) + Document/File (snake_case) DTOs
    ├── Mvvm/                          # ObservableObject, RelayCommand, converters
    ├── Services/                      # AppSettings, SessionState (DPAPI), API client
    ├── ViewModels/                    # Login / Register / Documents / Main (shell)
    └── Views/                         # WPF views for each view model
```

## Prerequisites

- **Windows 10/11 or Windows Server 2019/2022**
- **.NET 10 SDK** (`dotnet --list-sdks` shows `10.0.x`). It builds both targets; the
  .NET Framework 4.8 reference assemblies come from the
  `Microsoft.NETFramework.ReferenceAssemblies` NuGet package, so the 4.8 Developer Pack is
  not required.
- To run: the **.NET Framework 4.8 runtime** (preinstalled on current Windows) for `net48`, and
  the **.NET 10 Desktop Runtime** (`Microsoft.WindowsDesktop.App 10.0.x`, included with the
  SDK) for `net10.0-windows`.
- Optional IDE: **Visual Studio 2026** (MSBuild 18). The .NET 10 SDK requires MSBuild 18, so
  Visual Studio 2022 (MSBuild 17.x) can only build the `net48` target — see the note under
  [Build](#build).

## Configuration

The backend base URL is read from `OtterWorks.Desktop/appsettings.json` (copied next to the
executable on build):

```json
{
  "apiBaseUrl": "http://localhost:8080/api/v1",
  "persistTokens": false
}
```

- `apiBaseUrl` — the OtterWorks API gateway base. Default `http://localhost:8080/api/v1`
  (the app runs on the same host as the Docker Compose backend). Point this at any reachable
  gateway if the backend runs elsewhere.
- `persistTokens` — when `true`, the session is saved to
  `%APPDATA%\OtterWorks\session.dat`, DPAPI-encrypted for the current user, and restored on
  next launch.

## Running the backend

From the repository root (LocalStack emulates AWS — no cloud needed):

```bash
make infra-up && make up
# or, without make:
docker compose -f docker-compose.infra.yml -f docker-compose.yml up -d --build
```

Verify it is healthy:

```bash
curl http://localhost:8080/health      # -> {"status":"healthy",...}
```

## Build

Restore and build both targets in Release with the .NET SDK (restore is implicit):

```powershell
# From clients/windows-desktop
dotnet build OtterWorks.Desktop.sln -c Release

# Or a single target
dotnet build OtterWorks.Desktop.sln -c Release -f net48
dotnet build OtterWorks.Desktop.sln -c Release -f net10.0-windows
```

Each target gets its own output folder (`bin\Release\net48\` and
`bin\Release\net10.0-windows\`), each with its own copy of `appsettings.json`.

> **Visual Studio 2022 / MSBuild 17.x:** the .NET 10 SDK declares a minimum MSBuild of 18.0,
> so MSBuild 17.x silently falls back to an older installed SDK and fails the
> `net10.0-windows` target with `NETSDK1045`. Use `dotnet build` (or Visual Studio 2026). With
> VS 2022 you can still build the 4.8 target alone:
> `msbuild OtterWorks.Desktop\OtterWorks.Desktop.csproj -restore -p:Configuration=Release -p:TargetFramework=net48`.

## Run

```powershell
# .NET Framework 4.8
.\OtterWorks.Desktop\bin\Release\net48\OtterWorks.Desktop.exe

# .NET 10
.\OtterWorks.Desktop\bin\Release\net10.0-windows\OtterWorks.Desktop.exe
# or
dotnet run --project OtterWorks.Desktop -c Release -f net10.0-windows
```

Or pick the target framework in Visual Studio's run dropdown and press **F5**.

> **Gotcha:** the `net10.0-windows` apphost looks for the .NET runtime in `C:\Program Files\dotnet`
> (or the registered install). If .NET 10 was installed elsewhere (for example a per-user
> `dotnet-install.ps1` into `%USERPROFILE%\dotnet`), launching the EXE from Explorer shows
> "You must install or update .NET to run this application". Either launch the EXE from a
> PowerShell session after `$env:DOTNET_ROOT = "$env:USERPROFILE\dotnet"` (affects that session
> only), persist it for Explorer with `setx DOTNET_ROOT "%USERPROFILE%\dotnet"` (then sign out and
> back in), or install the .NET 10 Desktop Runtime system-wide.

## End-to-end flow

1. **Register** a new user (display name, email, password ≥ 8 chars).
2. You land on the **Documents** list — empty for a new account.
3. Type a title and click **New** — the document appears in the list.
4. Click **Log out**, then **Sign in** with the same credentials — the document is still
   there, proving it was persisted by the real backend.

## Verification screenshots

Captured on Windows against the OtterWorks backend (auth-service, document-service and
api-gateway) running locally, base URL `http://localhost:8080/api/v1`.

### 1. Register a new user
![Register](docs/screenshots/01-register.png)

### 2. Documents list — empty for a new account
![Empty documents list](docs/screenshots/02-documents-empty.png)

### 3. Create a document — it appears in the list
![Document created](docs/screenshots/03-document-created.png)

### 4. Log out
![Logged out](docs/screenshots/04-logged-out.png)

### 5. Log back in — the document persists
![Document persists after re-login](docs/screenshots/05-document-persists.png)

## API contract used

Base URL: `http://localhost:8080/api/v1`. All non-auth calls send `Authorization: Bearer
<accessToken>`.

| Method & path        | Request                                             | Response (shape)                                        |
|----------------------|-----------------------------------------------------|---------------------------------------------------------|
| `POST /auth/register`| `{ displayName, email, password }`                  | `{ accessToken, refreshToken, tokenType, expiresIn, user }` (camelCase) |
| `POST /auth/login`   | `{ email, password }`                               | same as register                                        |
| `GET /documents`     | query `page`, `size`                                | `{ items:[…], total, page, size, pages }` (snake_case)  |
| `POST /documents`    | `{ title }`                                         | created document object (snake_case)                    |
| `GET /files`         | query `page`, `page_size`                           | `{ files:[…], total, page, page_size }` (snake_case)    |

Auth payloads are camelCase while document/file payloads are snake_case; each model carries
explicit `[JsonProperty]` attributes so one serializer handles both.
