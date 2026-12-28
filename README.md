# GOOGLY — Full-Stack Personal AI Agent

**GOOGLY** is a full-stack personal AI agent built from scratch with a **native Android app (Kotlin + Jetpack Compose)** and a **cloud-deployed Python/FastAPI backend**, running **24×7 at \$0/month** on Render + Neon PostgreSQL.

---

## Architecture

```mermaid
flowchart LR
    A["Android App (Kotlin + Compose)"] -->|HTTPS| B["FastAPI Server (Render)"]
    A -.->|"Cold-start / Offline Fallback"| C["DirectGeminiClient (HTTPS)"]
    B --> D["Gemini API (with 503 retry)"]
    B --> E["MemoryStore (Neon PostgreSQL / SQLite)"]
    B --> F["Web Search (Tavily → Wikipedia → DuckDuckGo)"]
    B --> G["Image Search (Wikipedia API → DuckDuckGo)"]
    B --> H["File Tools (PDF / PPTX / AI Image Gen)"]
```

---

## Key Features

- **Native Android Client (Kotlin + Jetpack Compose):** Animated splash screen, salted **SHA-256 lock**, Material 3 chat UI, conversation history drawer, lightweight Markdown rendering, and uncropped remote image viewing (`ContentScale.Fit`).
- **24×7 Cloud Backend (FastAPI on Render):** Tool-calling loop with automatic 3-attempt retry on transient `503` errors, live UTC date injection, and universal file upload support.
- **Permanent Dual-Mode Memory:** Automatically switches between **Neon PostgreSQL** (`DATABASE_URL`) in production and local **SQLite** (`assistant_data.db`) during offline development—keeping user memories and chat histories persistent across app restarts.
- **Cloud-Resilient Search & Images:** Uses **Tavily → Wikipedia → DuckDuckGo** for live web search and **Wikipedia MediaWiki API → DuckDuckGo** for real web photos (bypassing cloud datacenter IP blocks).
- **Document & Media Generation:** Creates PDFs (`fpdf2`), PowerPoint decks (`python-pptx`), and AI-generated images on demand.
- **Graceful Fallback:** Falls back automatically to `DirectGeminiClient.kt` over HTTPS if the cloud server is unreachable or waking up from sleep.
- **Always-On Monitoring:** `/health` endpoint monitored via UptimeRobot to prevent free-tier cold starts.

---

## Project Structure

```text
GOOGLY/
├── my_ai_pro.py           # CLI + FastAPI backend, tool loop & dual-mode MemoryStore
├── requirements.txt       # Python dependencies (incl. psycopg[binary])
├── MainActivity.kt        # Jetpack Compose chat UI, drawer & server client
├── GooglyAuthFlow.kt      # Splash screen & salted SHA-256 authentication flow
├── DirectGeminiClient.kt  # Standalone HTTPS fallback client
├── ChatImageSupport.kt    # Uncropped remote image viewer
├── .gitignore             # Excludes local DBs, secrets & generated outputs
└── README.md              # Project documentation
```

---

## Tech Stack

- **Mobile:** Kotlin, Jetpack Compose, Material 3, `SharedPreferences`
- **Backend:** Python 3, FastAPI, Uvicorn, `fpdf2`, `python-pptx`, `psycopg[binary]`
- **Database:** Neon PostgreSQL (cloud) / SQLite (local fallback)
- **AI & Search:** Gemini API, Tavily API, Wikipedia MediaWiki API, DuckDuckGo
- **Hosting & Reliability:** Render (\$0 free tier), UptimeRobot (`/health` ping)

---

## Quick Setup (Local / Cloud)

1. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```
2. **Set environment variables** (never commit secrets):
   - `GEMINI_API_KEY` — required for Gemini API calls
   - `DATABASE_URL` — optional Neon PostgreSQL connection string (uses local SQLite if omitted)
   - `TAVILY_API_KEY` — optional key for live web search (falls back to Wikipedia → DuckDuckGo)
3. **Run the server:**
   ```bash
   python my_ai_pro.py --server
   ```
4. **Run the Android app:** Open the Kotlin files in **Android Studio**, point the server setting to your local or Render URL, build, and install.

---

## Verification

Stress-tested live on a **Redmi 13 5G** against the cloud backend (**109.5 / 110** across two rounds):
- **Round 1 (80/80):** Live current affairs, Physics, Chemistry, Biology, History & English Literature (with real Wikipedia portraits), Mechanical Engineering, and Electrical Engineering.
- **Round 2 (29.5/30):** Optimal `O(n)` / `O(1)` Trapping Rain Water (Python), JEE Advanced rotational pure rolling (`v = (5/7)v₀`), and definite integral evaluation via King's Property (`π/4`).

---

## Author

**Soham Bose** — B.Tech IT
