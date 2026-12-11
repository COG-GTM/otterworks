# OtterWorks Desktop (Windows)

A native **Windows desktop client** for the OtterWorks platform, built with **C#** and
**WPF** using the **MVVM** pattern. It is an SDK-style project that multi-targets **.NET 10**
(`net10.0-windows`) and **.NET Framework 4.8** (`net48`). It talks to the OtterWorks REST API
through the API gateway using `HttpClient`.

> **Migration status:** this client started as a classic .NET Framework 4.8 project
> (`packages.config`, MSBuild-only). It has been converted to an SDK-style project that builds
> with `dotnet build` for both .NET 10 and .NET Framework 4.8. It mirrors the core flow of
> the `frontend/web-app` React client.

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
├── global.json                       # pins the .NET 10 SDK
├── nuget.config                      # nuget.org package source
├── README.md
├── docs/screenshots/                 # verification screenshots (embedded below)
└── OtterWorks.Desktop/
    ├── OtterWorks.Desktop.csproj      # SDK-style WPF project (net10.0-windows;net48)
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
- **.NET 10 SDK** (`10.0.100` or later; pinned by `global.json`). It builds both targets: the
  `net48` reference assemblies come from the `Microsoft.NETFramework.ReferenceAssemblies.net48`
  NuGet package, so no .NET Framework Developer Pack or Visual Studio is required.
- To run: the **.NET 10 Desktop Runtime** (included with the SDK) for `net10.0-windows`, and
  the **.NET Framework 4.8 runtime** (preinstalled on current Windows) for `net48`.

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

From `clients/windows-desktop`:

```powershell
dotnet build OtterWorks.Desktop.sln -c Release                       # both targets
dotnet build OtterWorks.Desktop.sln -c Release -f net10.0-windows    # .NET 10 only
dotnet build OtterWorks.Desktop.sln -c Release -f net48              # .NET Framework 4.8 only
```

Or open `OtterWorks.Desktop.sln` in Visual Studio 2026 (18.0+) and build. Visual Studio 2022 17.14
only loads .NET 10 SDK feature band 10.0.1xx.

## Run

```powershell
.\OtterWorks.Desktop\bin\Release\net10.0-windows\OtterWorks.Desktop.exe   # .NET 10
.\OtterWorks.Desktop\bin\Release\net48\OtterWorks.Desktop.exe             # .NET Framework 4.8
```

Or `dotnet run --project OtterWorks.Desktop -f net10.0-windows`.

## Automated tests

Run these commands from `clients/windows-desktop`:

```powershell
dotnet test --project OtterWorks.Desktop.Tests -f net10.0-windows -c Release
dotnet test --project OtterWorks.Desktop.Tests -f net48 -c Release
```

On Linux, `dotnet test --project OtterWorks.Desktop.Tests -c Release -p:EnableWindowsTargeting=true`
runs the same service and model tests against source-linked code, without WPF or DPAPI persistence.
The optional live-gateway test is skipped unless `OTTERWORKS_API_BASE_URL` points to a disposable
OtterWorks backend; it creates an account and a document. Use the gateway root
(e.g. `http://localhost:8080`) as in the API suite, or include `/api/v1` for the desktop test.

The desktop migration workflow also checks `appsettings.json` and the visible sign-in button
in both Windows build outputs and the .NET 10 publish output.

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
