# OtterWorks Desktop (Windows)

A native **Windows desktop client** for the OtterWorks platform, built with **C# on .NET 10**
(LTS) using **WPF** and the **MVVM** pattern. It talks to the OtterWorks REST API through the
API gateway using `HttpClient`, and mirrors the core flow of the `frontend/web-app` React
client.

> **Migrated from .NET Framework 4.8.** The client started as a classic `.csproj` +
> `packages.config` app on .NET Framework 4.8. It is now an SDK-style project targeting
> `net10.0-windows` with `PackageReference`s; the app's behaviour, views and API contract are
> unchanged.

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
├── global.json                       # pins the .NET 10 SDK and the test runner
├── README.md
├── docs/screenshots/                 # verification screenshots (embedded below)
└── OtterWorks.Desktop/
    ├── OtterWorks.Desktop.csproj      # SDK-style WPF project, net10.0-windows
    ├── appsettings.json               # configurable backend base URL
    ├── App.xaml(.cs)                  # DI-free composition root + navigation templates
    ├── Models/                        # Auth (camelCase) + Document/File (snake_case) DTOs
    ├── Mvvm/                          # ObservableObject, RelayCommand, converters
    ├── Services/                      # AppSettings, SessionState (DPAPI), API client
    ├── ViewModels/                    # Login / Register / Documents / Main (shell)
    └── Views/                         # WPF views for each view model
└── OtterWorks.Desktop.Tests/          # xUnit v3 tests (see Tests)
```

## Prerequisites

- **Windows 10/11 or Windows Server 2019+** with the **.NET 10 Desktop Runtime** to run the app
  (included with the SDK)
- **.NET 10 SDK** (10.0.100 or later) to build — or **Visual Studio 2026** with the **.NET
  desktop development** workload

The project sets `EnableWindowsTargeting`, so it also compiles (but cannot run) on Linux and
macOS.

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

```powershell
# From clients/windows-desktop
dotnet build OtterWorks.Desktop.sln -c Release
```

Or open `OtterWorks.Desktop.sln` in Visual Studio and build.

## Tests

`OtterWorks.Desktop.Tests` (xUnit v3 on Microsoft.Testing.Platform) has two targets:

- `net10.0` — the UI-free models and services (API client, JSON contract, settings, in-memory
  session) against a loopback stub server. Runs on any OS.
- `net10.0-windows` — the view models' login/register/documents/logout flow and DPAPI session
  persistence. Added automatically on Windows; elsewhere `-p:IncludeWindowsTests=true` builds it
  but it cannot run.

```bash
# From clients/windows-desktop
dotnet test --project OtterWorks.Desktop.Tests

# Also exercise a running gateway (register, create, list, log out, log back in):
OTTERWORKS_API_BASE_URL=http://localhost:8080/api/v1 dotnet test --project OtterWorks.Desktop.Tests
```

Without `OTTERWORKS_API_BASE_URL` the live-gateway tests are skipped. CI runs both targets in
`.github/workflows/desktop-client.yml`.

## Run

```powershell
dotnet run --project OtterWorks.Desktop
# or
.\OtterWorks.Desktop\bin\Release\net10.0-windows\OtterWorks.Desktop.exe
```

Or press **F5** in Visual Studio.

## End-to-end flow

1. **Register** a new user (display name, email, password ≥ 8 chars).
2. You land on the **Documents** list — empty for a new account.
3. Type a title and click **New** — the document appears in the list.
4. Click **Log out**, then **Sign in** with the same credentials — the document is still
   there, proving it was persisted by the real backend.

## Verification screenshots

Captured on Windows (on the original .NET Framework 4.8 build) against the OtterWorks backend (auth-service, document-service and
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
