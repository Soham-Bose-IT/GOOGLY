# GOOGLY — Hybrid Full-Stack Personal AI Agent

**GOOGLY** is a full-stack personal AI agent built with a **Python (FastAPI + SQLite)** backend and a **native Android (Kotlin + Jetpack Compose)** mobile client. It supports both **24x7 standalone cloud chat** directly over HTTPS and a **local tool-enabled server mode** for persistent memory, live web search, real-time web image search, file analysis, PDF/PowerPoint generation, and AI image generation.

## Key Features

- **Hybrid Dual-Mode Architecture**
  - **Laptop Server Mode (`my_ai_pro.py --server`)**: Full agent mode with tool calling via FastAPI — SQLite multi-chat history, shared cross-chat memory, web search, real web image search, document/spreadsheet Q&A, PDF/PPTX generation, and AI image generation.
  - **24x7 Standalone Phone Mode (`DirectGeminiClient.kt`)**: Automatically falls back to calling the Gemini Developer API directly over HTTPS from Android when the local server is unreachable (no laptop required).
- **Native Android App (`GOOGLY` — Kotlin & Jetpack Compose)**
  - Animated splash screen, **salted SHA-256 app password lock** (`googly_auth_prefs`), and animated `WELCOME` transition (`GooglyAuthFlow.kt`).
  - Slide-out **Chat History** drawer, new chat creation, and chat deletion.
  - Custom lightweight Markdown renderer (`buildAnnotatedString`) with **zero extra third-party UI libraries**.
  - **In-chat real web image viewer (`ChatImageSupport.kt`)** using built-in `HttpURLConnection`, `BitmapFactory`, and `ContentScale.Fit` for uncropped image rendering with captions.
  - Universal file attachment picker (`OpenDocument()`) for images, PDFs, Excel, CSV, and text/code files.
  - Persistent `SharedPreferences` settings for server URL and API key (never hardcoded in source).
- **Backend Tools & Persistence (`my_ai_pro.py`)**
  - Powered by **`gemini-3.1-flash-lite`** with automatic 3-attempt retry handling on HTTP `503` errors.
  - **SQLite (`assistant_data.db`)**: `conversations`, `messages`, cross-chat `memories`, and `doc_chunks` tables with automatic schema migration.
  - **Live Web & Image Search (`ddgs`)**: Real-time web results (`search_web`) and direct public image links (`search_images`).
  - **Document Processing**: Native visual PDF input, Excel (`.xlsx`/`.xlsm`) parsing via `openpyxl`, CSV, and text/code ingestion.
  - **File Generation**: Magazine-style PDFs (`fpdf2`) and multi-layout 16:9 PowerPoint decks (`python-pptx`) saved to the host output directory (`my_ai_pro_outputs/`).
  - **AI Image Generation**: Hugging Face Inference API with automatic fallback and retries via Pollinations.ai.

## Tech Stack

| Layer | Technologies |
| --- | --- |
| **Android Client** | Kotlin, Jetpack Compose, Material 3, Coroutines, `HttpURLConnection`, `SharedPreferences`, SHA-256 |
| **Backend API** | Python 3, FastAPI, Uvicorn, Google GenAI SDK (`gemini-3.1-flash-lite`) |
| **Database** | SQLite (`conversations`, `messages`, `memories`, `doc_chunks`) |
| **Search & Tools** | `ddgs` (DuckDuckGo text & image search), `fpdf2`, `python-pptx`, `openpyxl` |
| **Security** | Salted SHA-256 app lock, `config.json` / `SharedPreferences` secret isolation, strict `.gitignore` |

## Project Structure

```text
GOOGLY/
├── my_ai_pro.py            # FastAPI server, CLI, SQLite store, and AI tools
├── requirements.txt        # Python dependencies
├── MainActivity.kt         # Main Compose chat UI, drawer, hybrid routing
├── GooglyAuthFlow.kt       # Animated splash, salted SHA-256 lock, welcome screen
├── DirectGeminiClient.kt   # Standalone 24x7 HTTPS Gemini fallback client
├── ChatImageSupport.kt     # Zero-dependency remote image loader & viewer
├── .gitignore
└── README.md
```

## Quick Setup (Zero Hardcoded Secrets)

### 1. Run the Python Backend
```bash
pip install -r requirements.txt
py my_ai_pro.py --server
```
On first run, enter your own **Gemini API key** (stored locally in `config.json`, which is ignored by Git).

- Health check: `http://127.0.0.1:8000/health`
- Find your local Wi-Fi IP (PowerShell):
  ```powershell
  (Get-NetIPAddress -AddressFamily IPv4 -InterfaceAlias "Wi-Fi").IPAddress
  ```

### 2. Run the Android App
1. Place the `.kt` files inside your Android Studio project under `app/src/main/java/com/example/googly/` (package `com.example.googly`).
2. Connect an Android device (or launch an emulator) and click **Run (`▶`)**.
3. Create your local app password on first launch (stored as a salted SHA-256 hash).
4. Tap **Server** inside the app:
   - **Laptop Server Mode (same hotspot/Wi-Fi):** `http://YOUR_LAPTOP_IP:8000`
   - **Android Emulator:** `http://10.0.2.2:8000` *(or `http://127.0.0.1:8000` after `adb reverse tcp:8000 tcp:8000`)*
   - **24x7 Standalone Phone Mode:** Paste your own Gemini API key in the settings dialog.

## Security & Privacy Notes

- **Zero secrets committed:** API keys live only in local `config.json` (backend) and Android `SharedPreferences` (device).
- **Local database excluded:** `assistant_data.db` and `my_ai_pro_outputs/` are excluded via `.gitignore`.
- **App lock:** Password is stored strictly as a salted SHA-256 hash and verified with constant-time comparison (`MessageDigest.isEqual`).

## Roadmap (v2)

- Cloud deployment (Render free tier) for 24x7 tool-enabled backend access with laptop off.
- Direct in-app download/preview on Android for server-generated PDFs and PowerPoint decks.
- Smarter tool-routing prompt rules so `create_pdf` triggers only when explicitly requested.
- Cleaner PDF rendering (strip literal Markdown tokens and prevent code-block splits across pages).
- Filter YouTube/stock watermarked thumbnails out of `search_images` results.
- Optional `X-Googly-Key` header enforcement enabled on Android.

## Author

**Soham Bose** — Built as a full-stack personal AI engineering project (Python + Native Android).
