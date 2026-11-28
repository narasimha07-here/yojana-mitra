# Yojana Mitra

Yojana Mitra helps people find Indian government welfare schemes, understand published benefits and eligibility conditions, check required documents, and reach official application pages. It includes a browser catalogue and a multilingual voice assistant. The government department administering each scheme makes the final eligibility decision.

The seed in this checkout contains **5,202 records**. There are **745 Central schemes** and **4,457 State or Union Territory schemes**. **5,174 records** have a documents list and **5** have reviewed yes/no eligibility questions in the seed. Other entries can show the published criteria for callers to check.

## Contents

- [Run the prototype with Docker Compose](#run-the-prototype-with-docker-compose)
- [How the app works](#how-the-app-works)
- [Source and file map](#source-and-file-map)
- [Local files and disk usage](#local-files-and-disk-usage)
- [Run locally on Windows](#run-locally-on-windows)
- [Environment settings](#environment-settings)
- [Refresh and review scheme data](#refresh-and-review-scheme-data)
- [Troubleshooting](#troubleshooting)

## Run the prototype with Docker Compose

Install Docker with the Compose plugin. Run the following from the project directory.

```sh
docker compose up --build
```

Open **http://localhost:8001** to see the Yojana Mitra phone page. Select **Browse government schemes** to search the catalogue, read official documents and apply links, and use the reviewed eligibility checks.

The prototype starts with SQLite and the bundled catalogue. Docker Compose requires no `.env` file, API credentials, PostgreSQL or local model weights. The phone page shows that the Murf key is unset. The optional Windows voice setup is below.

Stop the prototype with `docker compose down`. The readiness endpoint is `http://localhost:8001/api/health`.

## How the app works

| Page | What it provides |
| --- | --- |
| `/` | A rotary phone. Lift the handset, turn the dial, or tap to connect, then allow microphone access. The caller can speak in one language and answer in another. An explicit request can change the reply language. |
| `/schemes` | Browse schemes, open official pages, read documents and published criteria, or answer reviewed eligibility questions. The browser filter offers All, Central and Telangana. The voice catalogue can filter by other States and Union Territories. |
| `/admin` | Sign in to stage imports, review and publish a batch, inspect source changes, and approve public update notes. |
| `/api/health` | Readiness, database type, and current catalogue count. |
| `/docs` | Interactive FastAPI documentation for HTTP routes. |

The browser captures microphone audio through an AudioWorklet and streams it to FastAPI. FastAPI connects to Murf Finch Indic for transcription. The conversation uses the pending question, facts already given, selected government and region, and the latest caller reply. It searches the database by title, tags, category and published text. Gemma can interpret free-form replies, rephrase questions and choose the next step. Reviewed criteria use the eligibility rules engine. IndicTrans2 translates caller replies into English and assistant replies into the call language. Murf Falcon streams the spoken response, with captions in the UI.

The dialogue supports English (India), Assamese, Bengali, Gujarati, Hindi, Kannada, Malayalam, Marathi, Odia, Punjabi, Tamil and Telugu. Playback uses a compatible voice from the live Murf catalogue or, when available, an on-device voice.

| HTTP or WebSocket path | Purpose |
| --- | --- |
| `GET /api/schemes?q=scholarship&scope=all&offset=0&limit=50` | Search public records. The response includes `X-Total-Count`. |
| `GET /api/schemes/{slug}` | Read a public record by slug. |
| `POST /api/eligibility/check` | Accept a slug and reviewed answers as booleans or null. Return an assessment and an official URL. |
| `GET /api/updates` | List confirmed public source update notes. |
| `POST /api/conversation/start` and `/api/conversation/reset` | Start or reset the call state. |
| `POST /api/conversation/message` | Process a transcript with the current call state. |
| `POST /api/conversation/events` | Record browser diagnostics when local call logging is enabled. |
| `WS /api/voice/listen` and `WS /api/voice/play` | Stream transcription and playback through the web app. |
| `GET /api/voice/catalogue` | Return recognition languages and available playback voices. |
| `POST /api/voice/transcribe` and `POST /api/voice/speak` | HTTP audio endpoints for catalogue voice controls and fallback paths. |

The browser clears the live call state on hang-up. With `CALL_DEBUG_LOG=1`, logs can retain transcripts and replies after the call ends. The backend filters sensitive numbers before model use and redacts matching debug text. Keep live deployment logging off. Voice sends microphone audio to Murf. If enabled, Gemini fallback also receives the conversation context for its request.

## Source and file map

| Files | Role |
| --- | --- |
| `backend/__init__.py` and `config.py` | Python package and environment/database configuration. |
| `backend/main.py` and `database.py` | Web startup, API, database access and catalogue seeding. |
| `backend/conversation.py` | Language detection, pending questions, local lookup, model interpretation and scheme selection. |
| `backend/caller_profile.py` and `eligibility.py` | Validate stated facts and evaluate reviewed eligibility checks. |
| `backend/llm.py` and `translation.py` | Local llama.cpp, optional Gemini fallback, and two CPU translation models. |
| `backend/voice.py` and `call_log.py` | Murf streaming and HTTP endpoints, voice limits and optional diagnostics. |
| `backend/admin.py` and `monitoring.py` | Admin sessions, source review and published update notes. |
| `backend/import_review.py` and `enrich_schemes.py` | Stage and export the catalogue, with optional offline preparation of AI enrichment for review. |
| `frontend/phone.html`, `phone.css`, `phone-model.js`, `call.js`, `call-pcm.js` | Rotary phone, call lifecycle, streaming and microphone capture. |
| `frontend/index.html`, `styles.css`, `app.js`, `pcm.js` | Browser search, eligibility form and catalogue voice controls. |
| `frontend/review.html` and `review.js` | Import and source-review interface. |
| `frontend/assets/` and `frontend/vendor/` | Images, fonts and model assets, vendored Three.js, helpers and its license. |
| `scripts/start-local.ps1`, `start-language-model.ps1`, `stop-local.ps1` | Windows startup and shutdown. |
| `scripts/import_myscheme.py` and `review-all.ps1` | Collect public myScheme records, export to the seed or stage them for review. |
| `scripts/set-admin.py` and `build_phone_model.py` | Generate admin settings and an optional rotary phone GLB. The phone page builds its model in JavaScript. |
| `database/schemes.json` and `data/import-review.jsonl` | Required public seed and separate local raw collection. |
| `tests/` | App, monitoring and conversation tests. `test_scripted.py` is skipped because that implementation was removed. |
| `Dockerfile`, `docker-compose.yml`, `.dockerignore`, `requirements.txt` | Catalogue container, build exclusions and Python dependencies. |
| `.gitignore`, `.env.example`, `.vscode/settings.json` | Git exclusions, blank settings template, and local editor settings. |
| `.local/`, `.venv/` and `.research/` | Runtime files, Python environment and reference captures. |


## Run locally on Windows

### 1. Install dependencies

Install Python 3.13. Git is needed for publishing. Node.js is optional for JavaScript syntax checks in the Windows starter.

```powershell
Set-Location 'D:\tools\yojana-mitra'
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path -LiteralPath '.env')) {
    Copy-Item -LiteralPath '.env.example' -Destination '.env'
}
```

Use `.venv\Scripts\python.exe` directly, with or without activating the virtual environment. Keep your existing `.env` on a configured machine.

### 2. Start a catalogue-only demo with SQLite

Leave `DATABASE_URL` and `MURF_API_KEY` empty on a fresh copy. Variables already set in your shell take precedence over `.env`.

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8001
```

Open `http://127.0.0.1:8001/schemes`. Startup populates `data/yojana.sqlite3` from the seed. The readiness URL is `http://127.0.0.1:8001/api/health`. Press Ctrl+C in the same terminal to stop this foreground server.

### 3. Set up local voice and PostgreSQL on a fresh Windows machine

1. Obtain the PostgreSQL 18.7-2 Windows x64 binary distribution. Put the extracted `pgsql` directory at `.local\postgresql\18.7-2\pgsql`. The starter expects `bin\initdb.exe`, `bin\pg_ctl.exe` and `bin\psql.exe`. [PostgreSQL Windows downloads](https://www.postgresql.org/download/windows/)
2. Download `llama-b12776-bin-win-cpu-x64.zip`. Extract it so `llama-server.exe` and its DLLs are directly under `.local\language-model\llama`. [llama.cpp b12776](https://github.com/ggml-org/llama.cpp/releases/tag/b12776)
3. Fetch the pinned GGUF on a fresh installation. Confirm the checksum before renaming the file. [GGUF source](https://huggingface.co/bartowski/google_gemma-3-1b-it-GGUF/tree/116f76234503685a98f572982177b11d44ec8ff1) · [Gemma terms](https://ai.google.dev/gemma/terms)

   ```powershell
   New-Item -ItemType Directory -Path '.local\language-model' -Force | Out-Null
   .\.venv\Scripts\hf.exe download bartowski/google_gemma-3-1b-it-GGUF google_gemma-3-1b-it-Q4_K_M.gguf --revision 116f76234503685a98f572982177b11d44ec8ff1 --local-dir .local/language-model
   $gguf = '.local\language-model\google_gemma-3-1b-it-Q4_K_M.gguf'
   $sha = '12bf0fff8815d5f73a3c9b586bd8fee8e7b248c935de70dec367679873d0f29d'
   if ((Get-FileHash -Algorithm SHA256 -LiteralPath $gguf).Hash -ne $sha) { throw 'GGUF checksum mismatch.' }
   Rename-Item -LiteralPath $gguf -NewName 'gemma-3-1b-it-Q4_K_M.gguf'
   ```

4. Set `MURF_API_KEY` in your local `.env` for voice. Leave `DATABASE_URL` empty when provisioning a fresh project-local installation. The starter writes the private connection URL it creates. If `.env` already points elsewhere, use the direct Uvicorn command with that configuration.
5. Run `.\scripts\start-local.ps1 -SkipTests`. It starts PostgreSQL on `127.0.0.1:55432`, llama.cpp on `127.0.0.1:8091` when installed, and FastAPI on `127.0.0.1:8001`. With Murf configured, the app warms the translation models from local files or the Hub.
6. Open `http://127.0.0.1:8001/` to use the phone. Use `.\scripts\start-local.ps1 -Restart -SkipTests` to reload code or settings, and `.\scripts\stop-local.ps1` to stop the three project services.

## Environment settings

These settings are for optional local features. The Docker Compose prototype uses key-free defaults.

| Setting | Where | Effect |
| --- | --- | --- |
| `DATABASE_URL` | Secret if configured | Blank uses `data/yojana.sqlite3`. A deployed PostgreSQL database needs a reachable endpoint. |
| `MURF_API_KEY` | Secret | Enables Murf voice services and startup warm-up of the translation models. |
| `LLM_MODEL` | Variable | Defaults to `gemma-3-1b-it`. Match the llama.cpp alias. |
| `VOICE_MODEL_BUDGET` and `LOCAL_LLM_TIMEOUT` | Optional variables | Voice turn budget, default 8 seconds, and local provider limit, default 12 seconds. Individual calls may have shorter limits. |
| `GEMINI_FALLBACK` | Optional variable | Use `0` for Gemma-only operation. `1` enables fallback when its API key is configured. |
| `GEMINI_API_KEY` | Optional secret | Used when Gemini fallback is enabled. |
| `GEMINI_MODEL`, `GEMINI_TIMEOUT`, `GEMINI_REASONING` | Optional variables | Defaults are `gemini-flash-latest`, 8 seconds and `low`. |
| `CALL_DEBUG_LOG` | Variable | Use `0` by default. `1` enables local transcript and call-event logs. |
| `MONITOR_SOURCES` | Variable | Use `0` for the Compose prototype. `1` enables periodic checks. |
| `ADMIN_USERNAME` and `ADMIN_PASSWORD_HASH` | Secrets | Enable admin login. Generate them using `scripts/set-admin.py`. |
| `BHASHANTAR_MODEL` | Optional variable | Absolute path to an installed English-to-Indic checkpoint. |

The model endpoint in `backend/llm.py` is `http://127.0.0.1:8091/v1`. `LLM_MODEL` sets the alias. Deploying a separate remote inference service would require a configurable endpoint and authentication. The Windows setup runs Gemma on the same machine as FastAPI.

## Refresh and review scheme data

Perform collection on the Windows workstation. The deployed app reads its own database during calls.

### Collect public records and update the seed

```powershell
.\scripts\review-all.ps1 -CollectAll
```

This discovers Central and State or Union Territory listings from myScheme, fetches available detail fields including required documents, and writes `data/import-review.jsonl`. It resumes saved work and merges the public records into `database/schemes.json`. Ordinary collection and export use the public source without an AI API. Review the changed seed and the official links before committing it.

For a smaller import, use a separate local output file.

```powershell
.\.venv\Scripts\python.exe scripts/import_myscheme.py --state Telangana --central --limit 25 --out data/import-preview.jsonl
```

Use `.\scripts\review-all.ps1 -ExportOnly` to export the saved default `data/import-review.jsonl`. For another input or destination, run `python -m backend.import_review export INPUT_JSONL --out OUTPUT_JSON`. Use `--lang hi --out data/import-hi.jsonl` for Hindi source records. Pass slugs as positional arguments to fetch known schemes directly.

### Stage and publish a reviewed record

Run the commands against the intended database.

```powershell
.\.venv\Scripts\python.exe -m backend.import_review load data/import-review.jsonl
.\.venv\Scripts\python.exe -m backend.import_review list --limit 25
.\.venv\Scripts\python.exe -m backend.import_review show YOUR_SCHEME_SLUG
.\.venv\Scripts\python.exe -m backend.import_review template YOUR_SCHEME_SLUG --out data/reviewed-scheme.json
```

Review the fields with the source record and official page. Publish the reviewed file.

```powershell
.\.venv\Scripts\python.exe -m backend.import_review publish data/reviewed-scheme.json
```

Use `--lang hi` on `show` and `template` when reviewing Hindi sources. Use `--replace` only for a reviewed replacement. For bulk publication, inspect **Imported schemes** in `/admin` and choose **Verify and publish all**. The CLI equivalent is `preview-batch` followed by `publish-all --batch YOUR_BATCH_DIGEST`. Bulk publication skips existing live entries. The raw import file is excluded from the current Docker build, so use the local collection workflow or load a reviewed file into the intended database separately.

`backend.enrich_schemes` is an optional local model-assisted tool. It writes candidate localized metadata to `data/scheme-enrichment.jsonl`. Use `report` and `sample` to inspect results before any `apply` operation. It uses the provider configuration in `backend/llm.py`. Enabling Gemini for that workflow can use API credits.

### Review monitored changes

The monitor checks five configured schemes in the current code and saves changes as observations. Confirmed notes appear in **Source updates**. Edit the actual scheme data separately when a verified change affects eligibility or application instructions.

```powershell
.\.venv\Scripts\python.exe -m backend.monitoring run
.\.venv\Scripts\python.exe -m backend.monitoring status
.\.venv\Scripts\python.exe -m backend.monitoring pending
.\.venv\Scripts\python.exe -m backend.monitoring show 1
.\.venv\Scripts\python.exe -m backend.monitoring review 1 confirmed "Summary of the verified change"
```

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Docker cannot bind port 8001 | Stop another process listening on 8001, or change only the host side of the port mapping in `docker-compose.yml` and use the matching URL. |
| The Docker app is starting | The first build installs dependencies and startup seeds SQLite. Read the app logs with `docker compose logs app`. |
| Voice unavailable on the phone page | The Compose prototype uses the browser catalogue. For local voice, follow the Windows setup and configure `MURF_API_KEY`. |
| Local voice hears you but replies slowly or retries | Check that llama.cpp is on `127.0.0.1:8091`, its model alias matches `LLM_MODEL`, and the voice provider has available credits. |
| The catalogue count differs from the seed | An existing database can contain reviewed updates or previously published records. |
| Need to inspect a local call | Enable `CALL_DEBUG_LOG=1` locally and follow `.local/log.txt`. Logs can retain transcripts after hang-up. |
