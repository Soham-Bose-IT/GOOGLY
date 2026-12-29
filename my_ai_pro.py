import json
import os
import math
import re
import sqlite3
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import requests
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fpdf import FPDF
from google import genai
from google.genai import types
from huggingface_hub import InferenceClient
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches, Pt
from pydantic import BaseModel
from pypdf import PdfReader

try:
    from ddgs import DDGS
except ImportError:
    from duckduckgo_search import DDGS

APP_DIR = Path(__file__).resolve().parent
CONFIG_FILE = APP_DIR / "config.json"
DB_FILE = APP_DIR / "assistant_data.db"
OUTPUT_DIR = Path.home() / "Desktop" / "my_ai_pro_outputs"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
MODEL_NAME = "gemini-3.1-flash-lite"


def load_keys() -> tuple[str, str]:
    env_gemini = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_gemini:
        return env_gemini, os.environ.get("HF_TOKEN", "").strip()
    if CONFIG_FILE.exists():
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        if data.get("gemini_api_key"):
            return data["gemini_api_key"], data.get("hf_token", "")

    print("\n--- First-Time Setup ---")
    gemini_key = input("1. Paste your NEW Gemini API key and press Enter: ").strip()
    while not gemini_key:
        gemini_key = input("Gemini API key cannot be empty. Paste it here: ").strip()

    hf_token = input("2. Paste your Hugging Face token (hf_...) and press Enter: ").strip()

    CONFIG_FILE.write_text(
        json.dumps({"gemini_api_key": gemini_key, "hf_token": hf_token}, indent=2),
        encoding="utf-8",
    )
    print("Saved both keys! You won't need to enter them again.\n")
    return gemini_key, hf_token

def load_or_create_server_token() -> str:
    """Return a strong server password stored in config.json (never hardcoded)."""
    import secrets

    data = {}
    if CONFIG_FILE.exists():
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    token = data.get("server_password", "").strip()
    if not token:
        token = secrets.token_urlsafe(24)
        data["server_password"] = token
        CONFIG_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return token


class MemoryStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.database_url = os.environ.get("DATABASE_URL", "").strip()
        self.use_postgres = bool(self.database_url)
        if self.use_postgres:
            if self.database_url.startswith("postgres://"):
                self.database_url = "postgresql://" + self.database_url[len("postgres://"):]
            import psycopg
            from psycopg.rows import dict_row
            self._psycopg = psycopg
            self._dict_row = dict_row
            print("[MemoryStore] Using persistent PostgreSQL database (DATABASE_URL).", flush=True)
            with self._conn() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS conversations (
                        id SERIAL PRIMARY KEY,
                        title TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS messages (
                        id SERIAL PRIMARY KEY,
                        conversation_id INTEGER,
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS memories (
                        id SERIAL PRIMARY KEY,
                        fact TEXT NOT NULL UNIQUE,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS doc_chunks (
                        id SERIAL PRIMARY KEY,
                        filename TEXT NOT NULL,
                        chunk_index INTEGER NOT NULL,
                        content TEXT NOT NULL
                    )
                    """
                )
                conn.commit()
        else:
            print(f"[MemoryStore] Using local SQLite database ({self.db_path}).", flush=True)
            with self._conn() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS conversations (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        title TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        conversation_id INTEGER,
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS memories (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        fact TEXT NOT NULL UNIQUE,
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS doc_chunks (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        filename TEXT NOT NULL,
                        chunk_index INTEGER NOT NULL,
                        content TEXT NOT NULL
                    );
                    """
                )
                # Safely migrate older single-chat databases without losing messages
                cols = [r["name"] for r in conn.execute("PRAGMA table_info(messages)").fetchall()]
                if "conversation_id" not in cols:
                    conn.execute("ALTER TABLE messages ADD COLUMN conversation_id INTEGER")

                orphan_count = conn.execute(
                    "SELECT COUNT(*) AS c FROM messages WHERE conversation_id IS NULL"
                ).fetchone()["c"]
                if orphan_count > 0:
                    now = datetime.now(timezone.utc).isoformat()
                    cur = conn.execute(
                        "INSERT INTO conversations (title, created_at, updated_at) VALUES (?, ?, ?)",
                        ("Previous Chat", now, now),
                    )
                    legacy_id = cur.lastrowid
                    conn.execute(
                        "UPDATE messages SET conversation_id = ? WHERE conversation_id IS NULL",
                        (legacy_id,),
                    )

    def _conn(self):
        if self.use_postgres:
            return self._psycopg.connect(self.database_url, row_factory=self._dict_row)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _q(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.use_postgres else sql

    def create_conversation(self, title: str = "New Chat") -> dict:
        now = datetime.now(timezone.utc).isoformat()
        clean_title = (title or "New Chat").strip()[:60] or "New Chat"
        with self._conn() as conn:
            if self.use_postgres:
                row = conn.execute(
                    "INSERT INTO conversations (title, created_at, updated_at) VALUES (%s, %s, %s) RETURNING id",
                    (clean_title, now, now),
                ).fetchone()
                conv_id = row["id"]
                conn.commit()
            else:
                cur = conn.execute(
                    "INSERT INTO conversations (title, created_at, updated_at) VALUES (?, ?, ?)",
                    (clean_title, now, now),
                )
                conv_id = cur.lastrowid
        return {
            "id": conv_id,
            "title": clean_title,
            "created_at": now,
            "updated_at": now,
        }

    def list_conversations(self, limit: int = 50) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                self._q(
                    """
                    SELECT c.id, c.title, c.created_at, c.updated_at,
                           COUNT(m.id) AS message_count
                    FROM conversations c
                    LEFT JOIN messages m ON m.conversation_id = c.id
                    GROUP BY c.id
                    ORDER BY c.updated_at DESC, c.id DESC
                    LIMIT ?
                    """
                ),
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_conversation(self, conversation_id: int) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                self._q("SELECT id, title, created_at, updated_at FROM conversations WHERE id = ?"),
                (conversation_id,),
            ).fetchone()
        return dict(row) if row else None

    def update_conversation_title(self, conversation_id: int, title: str) -> None:
        clean_title = (title or "New Chat").strip()[:60] or "New Chat"
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                self._q("UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?"),
                (clean_title, now, conversation_id),
            )
            if self.use_postgres:
                conn.commit()

    def delete_conversation(self, conversation_id: int) -> bool:
        with self._conn() as conn:
            conn.execute(self._q("DELETE FROM messages WHERE conversation_id = ?"), (conversation_id,))
            cur = conn.execute(self._q("DELETE FROM conversations WHERE id = ?"), (conversation_id,))
            if self.use_postgres:
                conn.commit()
            return cur.rowcount > 0

    def add_message(self, role: str, content: str, conversation_id: int | None = None) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            if conversation_id is None:
                if self.use_postgres:
                    row = conn.execute(
                        "INSERT INTO conversations (title, created_at, updated_at) VALUES (%s, %s, %s) RETURNING id",
                        ("New Chat", now, now),
                    ).fetchone()
                    conversation_id = row["id"]
                else:
                    cur = conn.execute(
                        "INSERT INTO conversations (title, created_at, updated_at) VALUES (?, ?, ?)",
                        ("New Chat", now, now),
                    )
                    conversation_id = cur.lastrowid
            conn.execute(
                self._q("INSERT INTO messages (conversation_id, role, content, created_at) VALUES (?, ?, ?, ?)"),
                (conversation_id, role, content, now),
            )
            conn.execute(
                self._q("UPDATE conversations SET updated_at = ? WHERE id = ?"),
                (now, conversation_id),
            )
            if self.use_postgres:
                conn.commit()
        return int(conversation_id)

    def recent_messages(self, limit: int = 20, conversation_id: int | None = None) -> list[dict]:
        with self._conn() as conn:
            if conversation_id is None:
                rows = conn.execute(
                    self._q("SELECT role, content, created_at FROM messages ORDER BY id DESC LIMIT ?"),
                    (limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    self._q("SELECT role, content, created_at FROM messages WHERE conversation_id = ? ORDER BY id DESC LIMIT ?"),
                    (conversation_id, limit),
                ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def get_conversation_messages(self, conversation_id: int) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                self._q("SELECT role, content, created_at FROM messages WHERE conversation_id = ? ORDER BY id ASC"),
                (conversation_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def recent_other_chat_titles(self, exclude_id: int | None, limit: int = 5) -> list[str]:
        with self._conn() as conn:
            if exclude_id is None:
                rows = conn.execute(
                    self._q("SELECT title FROM conversations ORDER BY updated_at DESC LIMIT ?"),
                    (limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    self._q("SELECT title FROM conversations WHERE id != ? ORDER BY updated_at DESC LIMIT ?"),
                    (exclude_id, limit),
                ).fetchall()
        return [r["title"] for r in rows if r["title"] and r["title"] != "New Chat"]

    def save_memory(self, fact: str) -> bool:
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            if self.use_postgres:
                cur = conn.execute(
                    "INSERT INTO memories (fact, created_at) VALUES (%s, %s) ON CONFLICT (fact) DO NOTHING",
                    (fact.strip(), now),
                )
                conn.commit()
            else:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO memories (fact, created_at) VALUES (?, ?)",
                    (fact.strip(), now),
                )
            return cur.rowcount > 0

    def list_memories(self) -> list[str]:
        with self._conn() as conn:
            rows = conn.execute("SELECT fact FROM memories ORDER BY id DESC").fetchall()
        return [r["fact"] for r in rows]

    def ingest_file(self, file_path: str) -> str:
        path = Path(file_path.strip('"').strip("'")).expanduser()
        if not path.exists():
            return f"File not found: {path}"

        if path.suffix.lower() == ".pdf":
            reader = PdfReader(str(path))
            text = "\n".join(p.extract_text() or "" for p in reader.pages)
        else:
            text = path.read_text(encoding="utf-8", errors="ignore")

        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            return "Could not extract any text from that file."

        chunks = [text[i : i + 900] for i in range(0, len(text), 750)]
        with self._conn() as conn:
            conn.execute(self._q("DELETE FROM doc_chunks WHERE filename = ?"), (path.name,))
            for idx, chunk in enumerate(chunks):
                conn.execute(
                    self._q("INSERT INTO doc_chunks (filename, chunk_index, content) VALUES (?, ?, ?)"),
                    (path.name, idx, chunk),
                )
            if self.use_postgres:
                conn.commit()
        return f"Loaded '{path.name}' ({len(chunks)} searchable sections)."

    def search_docs(self, query: str, top_k: int = 4) -> str:
        tokens = re.findall(r"[a-z0-9]+", query.lower())
        if not tokens:
            return "Empty query."
        with self._conn() as conn:
            rows = conn.execute("SELECT filename, chunk_index, content FROM doc_chunks").fetchall()
        if not rows:
            return "No documents uploaded yet."

        docs = [re.findall(r"[a-z0-9]+", r["content"].lower()) for r in rows]
        df = Counter()
        for d in docs:
            df.update(set(d))
        q_counts = Counter(tokens)

        scored = []
        for row, d in zip(rows, docs):
            if not d:
                continue
            tf = Counter(d)
            score = sum(
                (tf[t] / len(d)) * q_counts[t] * (math.log((len(rows) + 1) / (df[t] + 1)) + 1.0)
                for t in q_counts
                if t in tf
            )
            if score > 0:
                scored.append((score, f"[{row['filename']} #{row['chunk_index']}]\n{row['content']}"))

        scored.sort(key=lambda x: x[0], reverse=True)
        return "\n\n".join(item[1] for item in scored[:top_k]) or "No matching sections found."


def _safe_latin(text: str) -> str:
    replacements = {
        "\u2014": "--",
        "\u2013": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2022": "-",
        "\u2192": "->",
        "\u2248": "~=",
    }
    for k, v in replacements.items():
        text = text.replace(k, v)
    return text.encode("latin-1", "replace").decode("latin-1")


class StyledPDF(FPDF):
    doc_title: str = "Personal AI Assistant"

    def header(self) -> None:
        if self.page_no() > 1:
            self.set_font("Helvetica", "B", 8)
            self.set_text_color(100, 116, 139)
            self.cell(0, 5, _safe_latin(self.doc_title), align="L")
            self.set_font("Helvetica", "I", 8)
            self.cell(0, 5, "Personal AI Assistant", align="R")
            self.ln(6)
            self.set_draw_color(226, 232, 240)
            self.line(16, self.get_y(), 194, self.get_y())
            self.ln(4)

    def footer(self) -> None:
        self.set_y(-13)
        self.set_draw_color(226, 232, 240)
        self.line(16, self.get_y() - 1, 194, self.get_y() - 1)
        self.set_font("Helvetica", size=8.5)
        self.set_text_color(100, 116, 139)
        self.cell(0, 8, f"Page {self.page_no()} of {{nb}}", align="C")


def build_tools(store: MemoryStore, hf_token: str):
    def get_current_time() -> str:
        """Get the current local date and time."""
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def search_web(query: str) -> str:
        """Search the live web (Tavily API if configured -> Wikipedia API -> DuckDuckGo fallback)."""
        tavily_key = os.environ.get("TAVILY_API_KEY", "").strip()
        if tavily_key:
            try:
                resp = requests.post(
                    "https://api.tavily.com/search",
                    json={
                        "api_key": tavily_key,
                        "query": query,
                        "search_depth": "basic",
                        "max_results": 5,
                    },
                    timeout=10,
                )
                if resp.ok:
                    results = resp.json().get("results", [])
                    if results:
                        print(f"[search_web] Tavily returned {len(results)} result(s) for {query!r}", flush=True)
                        return "\n\n".join(
                            f"{i}. {r.get('title', '')}\nURL: {r.get('url', '')}\n{r.get('content', '')}"
                            for i, r in enumerate(results, 1)
                        )
                else:
                    print(f"[search_web] Tavily HTTP {resp.status_code} for {query!r}", flush=True)
            except Exception as exc:
                print(f"[search_web] Tavily error for {query!r}: {exc}", flush=True)

        # Fast, cloud-friendly Wikipedia API (never hangs or blocks Render IPs)
        headers = {"User-Agent": "GOOGLY-Personal-AI/1.0 (https://github.com/Soham-Bose-IT/GOOGLY)"}
        try:
            resp = requests.get(
                "https://en.wikipedia.org/w/api.php",
                params={
                    "action": "query",
                    "list": "search",
                    "srsearch": query,
                    "srlimit": 4,
                    "format": "json",
                },
                headers=headers,
                timeout=8,
            )
            if resp.ok:
                hits = resp.json().get("query", {}).get("search", [])
                if hits:
                    print(f"[search_web] Wikipedia returned {len(hits)} result(s) for {query!r}", flush=True)
                    lines = []
                    for i, h in enumerate(hits, 1):
                        title = (h.get("title") or query).strip()
                        snippet = re.sub(r"<[^>]+>", "", (h.get("snippet") or "")).strip()
                        url = f"https://en.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"
                        lines.append(f"{i}. {title}\nURL: {url}\n{snippet}")
                    return "\n\n".join(lines)
        except Exception as exc:
            print(f"[search_web] Wikipedia error for {query!r}: {exc}", flush=True)

        # Last fallback: DuckDuckGo
        try:
            with DDGS(timeout=6) as ddgs:
                results = list(ddgs.text(query, max_results=5))
            if results:
                return "\n\n".join(
                    f"{i}. {r.get('title', '')}\nURL: {r.get('href', '')}\n{r.get('body', '')}"
                    for i, r in enumerate(results, 1)
                )
        except Exception as exc:
            print(f"[search_web] DuckDuckGo fallback error for {query!r}: {exc}", flush=True)

        return "No web results found."

    def search_images(query: str) -> str:
        """Search for real web photos (Tavily first, Wikipedia/Wikimedia fallback, DuckDuckGo last)."""
        lines = []
        # 1. Tavily Web Images (best for both famous and trending/viral figures)
        tavily_key = os.environ.get("TAVILY_API_KEY", "").strip()
        if tavily_key:
            try:
                t_resp = requests.post(
                    "https://api.tavily.com/search",
                    json={
                        "api_key": tavily_key,
                        "query": query,
                        "search_depth": "basic",
                        "include_images": True,
                        "max_results": 5,
                    },
                    timeout=10,
                )
                if t_resp.ok:
                    for item in t_resp.json().get("images", []) or []:
                        img_url = (item.get("url", "") if isinstance(item, dict) else str(item)).strip()
                        low = img_url.lower()
                        if not img_url.startswith("http") or any(bad in low for bad in ("svg", "ytimg.com", "youtube.com", "lookaside.", "fbsbx.com", "fbcdn.net", "cdninstagram.com")):
                            continue
                        md = "!" + "[" + query + "](" + img_url + ")"
                        lines.append(f"{len(lines) + 1}. {md}\nSource: Tavily Web Images")
                        if len(lines) >= 3:
                            break
                    if lines:
                        print(f"[search_images] Tavily returned {len(lines)} image(s) for {query!r}", flush=True)
                        return "\n\n".join(lines)
                print(f"[search_images] Tavily returned 0 images (HTTP {t_resp.status_code}) for {query!r}", flush=True)
            except Exception as exc:
                print(f"[search_images] Tavily image error for {query!r}: {exc}", flush=True)

        # 2. Wikipedia/Wikimedia fallback
        headers = {"User-Agent": "GOOGLY-Personal-AI/1.0 (https://github.com/Soham-Bose-IT/GOOGLY)"}
        try:
            resp = requests.get(
                "https://en.wikipedia.org/w/api.php",
                params={
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": query,
                    "gsrlimit": 4,
                    "prop": "pageimages|info",
                    "piprop": "thumbnail",
                    "pithumbsize": 900,
                    "inprop": "url",
                    "format": "json",
                },
                headers=headers,
                timeout=10,
            )
            if resp.ok:
                pages = resp.json().get("query", {}).get("pages", {})
                ordered = sorted(pages.values(), key=lambda x: x.get("index", 999))
                for page in ordered:
                    img_url = (page.get("thumbnail", {}) or {}).get("source", "").strip()
                    title = (page.get("title") or query).strip()
                    page_url = (page.get("fullurl") or "").strip()
                    if img_url and "svg" not in img_url.lower():
                        md = "!" + "[" + title + "](" + img_url + ")"
                        lines.append(f"{len(lines) + 1}. {md}\nSource: {page_url}")
                    if len(lines) >= 3:
                        break
                if lines:
                    print(f"[search_images] Wikipedia returned {len(lines)} image(s) for {query!r}", flush=True)
                    return "\n\n".join(lines)
            print(f"[search_images] Wikipedia returned 0 images (HTTP {resp.status_code}) for {query!r}", flush=True)
        except Exception as exc:
            print(f"[search_images] Wikipedia error for {query!r}: {exc}", flush=True)

        # 3. DuckDuckGo last fallback
        try:
            with DDGS(timeout=6) as ddgs:
                results = list(ddgs.images(query, max_results=6))
            for r in results:
                title = (r.get("title") or query).strip()
                img_url = (r.get("image") or "").strip()
                page_url = (r.get("url") or "").strip()
                low = (img_url + " " + page_url).lower()
                if not img_url or "ytimg.com" in low or "youtube.com" in low:
                    continue
                md = "!" + "[" + title + "](" + img_url + ")"
                lines.append(f"{len(lines) + 1}. {md}\nSource: {page_url}")
                if len(lines) >= 3:
                    break
            return "\n\n".join(lines) if lines else "No direct image links found."
        except Exception as exc:
            return f"Image search error: {exc}"

    def save_memory(fact: str) -> str:
        """Save an important user preference, goal, or personal fact for future chats."""
        return "Saved to memory." if store.save_memory(fact) else "Already remembered."

    def search_documents(query: str) -> str:
        """Search inside PDFs or text documents the user has uploaded."""
        return store.search_docs(query)

    def generate_image(prompt: str, filename: str = "generated_image") -> str:
        """Generate an image from a text description and save it as a PNG inside my_ai_pro_outputs."""
        safe_name = Path(filename).stem + ".png"
        out_path = OUTPUT_DIR / safe_name

        errors = []
        if hf_token:
            hf_client = InferenceClient(api_key=hf_token)
            for model_id in ("black-forest-labs/FLUX.1-dev", "stabilityai/stable-diffusion-xl-base-1.0"):
                try:
                    image = hf_client.text_to_image(prompt=prompt, model=model_id)
                    image.save(str(out_path))
                    return f"Created image at: {out_path}"
                except Exception as exc:
                    errors.append(f"{model_id}: {exc}")

        try:
            url = f"https://image.pollinations.ai/prompt/{quote(prompt)}?width=1024&height=1024&nologo=true"
            resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=60)
            resp.raise_for_status()
            if "image" not in resp.headers.get("Content-Type", ""):
                raise ValueError(f"Unexpected response type: {resp.headers.get('Content-Type')}")
            out_path.write_bytes(resp.content)
            return f"Created image at: {out_path}"
        except Exception as exc:
            errors.append(f"Pollinations: {exc}")

        err_msg = "Image generation failed: " + " | ".join(errors)
        print(f"[Debug] {err_msg}")
        return err_msg

    def create_pdf(
        filename: str,
        title: str,
        body_text: str,
        subtitle: str = "Comprehensive Study & Reference Guide",
        image_path: str = "",
    ) -> str:
        """Create a magazine-quality, designer-styled PDF on the user's Desktop inside my_ai_pro_outputs.
        Supports Markdown: '## Section', '### Subheading', '**bold**', '- bullet', '1. numbered',
        '| col1 | col2 |' tables, '```code```' blocks, and '> Callout note'.
        Optionally pass image_path to embed a visual diagram or illustration."""
        try:
            from fpdf.fonts import FontFace

            safe_name = Path(filename).stem + ".pdf"
            out_path = OUTPUT_DIR / safe_name
            pdf = StyledPDF()
            pdf.doc_title = title
            pdf.alias_nb_pages()
            pdf.set_margins(16, 16, 16)
            pdf.set_auto_page_break(auto=True, margin=18)
            pdf.add_page()

            # Hero Banner
            pdf.set_fill_color(15, 23, 42)
            pdf.rect(0, 0, 210, 44, style="F")
            pdf.set_fill_color(30, 41, 59)
            pdf.ellipse(162, -14, 60, 60, style="F")
            pdf.set_fill_color(56, 189, 248)
            pdf.rect(0, 44, 210, 2.2, style="F")

            # Pill tag
            pdf.set_fill_color(30, 58, 138)
            pdf.rect(16, 7.5, 34, 5.5, style="F", round_corners=True, corner_radius=2)
            pdf.set_xy(16, 7.8)
            pdf.set_font("Helvetica", "B", 7.5)
            pdf.set_text_color(125, 211, 252)
            pdf.cell(34, 5, "AI BRIEFING", align="C")

            # Title & Subtitle
            pdf.set_xy(16, 15.5)
            pdf.set_font("Helvetica", "B", 19)
            pdf.set_text_color(255, 255, 255)
            pdf.multi_cell(172, 8.5, _safe_latin(title))

            pdf.set_xy(16, 33)
            pdf.set_font("Helvetica", size=9.5)
            pdf.set_text_color(148, 163, 184)
            pdf.cell(178, 6, _safe_latin(f"{subtitle}   |   {datetime.now().strftime('%B %d, %Y')}"))

            pdf.set_xy(16, 52)
            usable_w = pdf.w - pdf.l_margin - pdf.r_margin

            if image_path:
                img_file = Path(image_path.strip('"').strip("'")).expanduser()
                if img_file.exists():
                    pdf.image(str(img_file), x=16, w=usable_w)
                    pdf.ln(5)

            lines = body_text.splitlines()
            i = 0
            section_num = 0

            while i < len(lines):
                raw = lines[i]
                stripped = raw.strip()
                pdf.set_x(pdf.l_margin)

                if not stripped:
                    pdf.ln(2.5)
                    i += 1
                    continue

                # Code / Formula Block
                if stripped.startswith("```"):
                    code_lines = []
                    i += 1
                    while i < len(lines) and not lines[i].strip().startswith("```"):
                        code_lines.append(lines[i])
                        i += 1
                    i += 1
                    if code_lines:
                        if pdf.get_y() > 240:
                            pdf.add_page()
                        pdf.ln(1.5)
                        pdf.set_fill_color(15, 23, 42)
                        pdf.set_text_color(226, 232, 240)
                        pdf.set_font("Courier", size=9)
                        block_text = _safe_latin("\n".join(code_lines))
                        pdf.set_x(18)
                        pdf.multi_cell(usable_w - 4, 5.2, block_text, fill=True, padding=(3, 4, 3, 4))
                        pdf.ln(3)
                    continue

                # Markdown Table
                if stripped.startswith("|") and "|" in stripped[1:]:
                    table_rows = []
                    while i < len(lines) and lines[i].strip().startswith("|"):
                        row_str = lines[i].strip().strip("|")
                        cells = [c.strip() for c in row_str.split("|")]
                        if not all(re.fullmatch(r":?-+:?", c or "-") for c in cells):
                            table_rows.append(cells)
                        i += 1
                    if table_rows:
                        if pdf.get_y() > 235:
                            pdf.add_page()
                        pdf.ln(2)
                        col_count = max(len(r) for r in table_rows)
                        norm_rows = [r + [""] * (col_count - len(r)) for r in table_rows]
                        headings_style = FontFace(
                            emphasis="BOLD",
                            color=(255, 255, 255),
                            fill_color=(15, 23, 42),
                            size_pt=9.5,
                        )
                        pdf.set_font("Helvetica", size=9.2)
                        pdf.set_text_color(30, 41, 59)
                        pdf.set_fill_color(241, 245, 249)
                        with pdf.table(
                            borders_layout="HORIZONTAL_LINES",
                            cell_fill_color=(248, 250, 252),
                            cell_fill_mode="ROWS",
                            headings_style=headings_style,
                            line_height=5.5,
                            padding=(2.5, 3, 2.5, 3),
                            width=usable_w,
                        ) as table:
                            for r_idx, r_data in enumerate(norm_rows):
                                row = table.row()
                                for c_val in r_data:
                                    clean_cell = re.sub(r"\*\*(.*?)\*\*", r"\1", c_val)
                                    row.cell(_safe_latin(clean_cell))
                        pdf.ln(3.5)
                    continue

                # Section Heading (##)
                if stripped.startswith("## ") or (stripped.startswith("##") and not stripped.startswith("###")):
                    if pdf.get_y() > 245:
                        pdf.add_page()
                    pdf.ln(3.5)
                    section_num += 1
                    heading = stripped.lstrip("# ").strip()
                    y_h = pdf.get_y()
                    pdf.set_fill_color(2, 132, 199)
                    pdf.rect(16, y_h + 0.5, 8.5, 6.2, style="F", round_corners=True, corner_radius=1.8)
                    pdf.set_xy(16, y_h + 0.8)
                    pdf.set_font("Helvetica", "B", 9.5)
                    pdf.set_text_color(255, 255, 255)
                    pdf.cell(8.5, 5.8, f"{section_num:02d}", align="C")

                    pdf.set_xy(27, y_h + 0.2)
                    pdf.set_font("Helvetica", "B", 13)
                    pdf.set_text_color(15, 23, 42)
                    pdf.multi_cell(usable_w - 11, 6.8, _safe_latin(heading))
                    y_line = pdf.get_y() + 1
                    pdf.set_draw_color(203, 213, 225)
                    pdf.line(16, y_line, 194, y_line)
                    pdf.ln(3)
                    i += 1
                    continue

                # Subheading (###)
                if stripped.startswith("###"):
                    if pdf.get_y() > 255:
                        pdf.add_page()
                    pdf.ln(2)
                    sub = stripped.lstrip("# ").strip()
                    pdf.set_font("Helvetica", "B", 11)
                    pdf.set_text_color(30, 58, 138)
                    pdf.multi_cell(usable_w, 6, _safe_latin(sub))
                    pdf.ln(1)
                    i += 1
                    continue

                # Callout Box (>)
                if stripped.startswith(">"):
                    note_lines = []
                    while i < len(lines) and lines[i].strip().startswith(">"):
                        note_lines.append(lines[i].strip().lstrip("> ").strip())
                        i += 1
                    note = " ".join(note_lines)
                    if pdf.get_y() > 235:
                        pdf.add_page()
                    pdf.ln(2)
                    page_before = pdf.page_no()
                    y_start = pdf.get_y()
                    pdf.set_fill_color(239, 246, 255)
                    pdf.set_x(19.5)
                    pdf.set_font("Helvetica", size=10)
                    pdf.set_text_color(30, 41, 59)
                    pdf.multi_cell(usable_w - 4.5, 5.8, _safe_latin(note), fill=True, markdown=True, padding=(2.5, 3, 2.5, 3))
                    y_end = pdf.get_y()
                    if pdf.page_no() == page_before and y_end > y_start:
                        pdf.set_fill_color(2, 132, 199)
                        pdf.rect(16, y_start, 2.5, y_end - y_start, style="F")
                    pdf.ln(3)
                    continue

                # Bullet Points
                if stripped.startswith(("- ", "* ")):
                    y_b = pdf.get_y()
                    if y_b > 268:
                        pdf.add_page()
                        y_b = pdf.get_y()
                    pdf.set_fill_color(2, 132, 199)
                    pdf.ellipse(18.5, y_b + 2.1, 1.8, 1.8, style="F")
                    pdf.set_x(23)
                    pdf.set_font("Helvetica", size=10.2)
                    pdf.set_text_color(30, 41, 59)
                    pdf.multi_cell(usable_w - 7, 5.8, _safe_latin(stripped[2:]), markdown=True)
                    pdf.ln(0.8)
                    i += 1
                    continue

                # Standard Paragraph
                pdf.set_font("Helvetica", size=10.2)
                pdf.set_text_color(30, 41, 59)
                pdf.multi_cell(usable_w, 5.8, _safe_latin(stripped), markdown=True)
                pdf.ln(1)
                i += 1

            pdf.output(str(out_path))
            return f"Created magazine-style PDF at: {out_path}"
        except Exception as exc:
            err_msg = f"PDF creation failed: {exc}"
            print(f"[Debug] {err_msg}")
            return err_msg

    def create_powerpoint(
        filename: str,
        deck_title: str,
        slides_spec: str,
        subtitle: str = "An Overview & Key Highlights",
    ) -> str:
        """Create a multi-layout, executive-grade 16:9 PowerPoint (.pptx) in my_ai_pro_outputs.
        Pass `slides_spec` as a JSON array of slide objects. Each object has:
        - "title": Slide title (do not repeat it in the body)
        - "layout": One of "cards" (3-4 items in "items"), "process" (3-5 sequential steps in "items"),
                    "table" ("headers": [...], "rows": [[...], ...]), or "split" ("callout": "...", "items": [...], optional "image_path": "...")
        Example:
        [{"title": "Overview", "layout": "cards", "items": ["Point A", "Point B", "Point C", "Point D"]},
         {"title": "Process Flow", "layout": "process", "items": ["Step 1: ...", "Step 2: ...", "Step 3: ..."]},
         {"title": "Comparison", "layout": "table", "headers": ["Feature", "Option A", "Option B"], "rows": [["Speed", "Fast", "Slow"]]},
         {"title": "Key Takeaways", "layout": "split", "callout": "Big insight here", "items": ["Detail 1", "Detail 2"]}]"""
        try:
            safe_name = Path(filename).stem + ".pptx"
            out_path = OUTPUT_DIR / safe_name
            slides_data = json.loads(slides_spec)
            if not isinstance(slides_data, list) or not slides_data:
                raise ValueError("slides_spec must be a non-empty JSON list.")

            prs = Presentation()
            prs.slide_width = Inches(13.333)
            prs.slide_height = Inches(7.5)
            blank = prs.slide_layouts[6]

            navy = RGBColor(15, 23, 42)
            deep_blue = RGBColor(30, 41, 59)
            card_dark = RGBColor(23, 37, 84)
            slate = RGBColor(30, 41, 59)
            accent = RGBColor(56, 189, 248)
            accent_blue = RGBColor(2, 132, 199)
            accent_alt = RGBColor(99, 102, 241)
            bg_light = RGBColor(241, 245, 249)
            soft_blue = RGBColor(239, 246, 255)
            white = RGBColor(255, 255, 255)
            muted = RGBColor(148, 163, 184)
            border = RGBColor(203, 213, 225)

            # Cover Slide
            cover = prs.slides.add_slide(blank)
            cover.background.fill.solid()
            cover.background.fill.fore_color.rgb = navy

            for x, y, w, h, fill_c, line_c in [
                (8.6, -1.2, 6.2, 6.2, card_dark, None),
                (9.8, 2.5, 4.5, 4.5, deep_blue, accent),
                (11.3, 0.8, 1.2, 1.2, accent, None),
            ]:
                ov = cover.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x), Inches(y), Inches(w), Inches(h))
                ov.fill.solid()
                ov.fill.fore_color.rgb = fill_c
                if line_c:
                    ov.line.color.rgb = line_c
                    ov.line.width = Pt(2)
                else:
                    ov.line.fill.background()

            pill = cover.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.95), Inches(1.75), Inches(2.5), Inches(0.45))
            pill.fill.solid()
            pill.fill.fore_color.rgb = card_dark
            pill.line.color.rgb = accent
            pill.adjustments[0] = 0.5
            pp = pill.text_frame.paragraphs[0]
            pp.text = "PRESENTATION"
            pp.alignment = PP_ALIGN.CENTER
            pp.font.name = "Calibri"
            pp.font.size = Pt(12)
            pp.font.bold = True
            pp.font.color.rgb = accent

            bar = cover.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.95), Inches(2.5), Inches(0.14), Inches(2.4))
            bar.fill.solid()
            bar.fill.fore_color.rgb = accent
            bar.line.fill.background()

            t_box = cover.shapes.add_textbox(Inches(1.35), Inches(2.45), Inches(7.5), Inches(1.8))
            t_box.text_frame.word_wrap = True
            p = t_box.text_frame.paragraphs[0]
            p.text = deck_title
            p.font.name = "Calibri"
            p.font.size = Pt(44)
            p.font.bold = True
            p.font.color.rgb = white

            s_box = cover.shapes.add_textbox(Inches(1.35), Inches(4.4), Inches(7.2), Inches(0.9))
            s_box.text_frame.word_wrap = True
            sp = s_box.text_frame.paragraphs[0]
            sp.text = subtitle
            sp.font.name = "Calibri"
            sp.font.size = Pt(20)
            sp.font.color.rgb = muted

            def add_header_footer(slide, title_text: str, idx: int):
                slide.background.fill.solid()
                slide.background.fill.fore_color.rgb = bg_light
                hdr = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), Inches(13.333), Inches(1.2))
                hdr.fill.solid()
                hdr.fill.fore_color.rgb = navy
                hdr.line.fill.background()

                ln = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0), Inches(1.2), Inches(13.333), Inches(0.06))
                ln.fill.solid()
                ln.fill.fore_color.rgb = accent
                ln.line.fill.background()

                ht = slide.shapes.add_textbox(Inches(0.75), Inches(0.26), Inches(10.5), Inches(0.7))
                hp = ht.text_frame.paragraphs[0]
                hp.text = title_text
                hp.font.name = "Calibri"
                hp.font.size = Pt(28)
                hp.font.bold = True
                hp.font.color.rgb = white

                nb = slide.shapes.add_textbox(Inches(11.6), Inches(0.32), Inches(1.0), Inches(0.5))
                np = nb.text_frame.paragraphs[0]
                np.text = f"{idx:02d}"
                np.alignment = PP_ALIGN.RIGHT
                np.font.name = "Calibri"
                np.font.size = Pt(22)
                np.font.bold = True
                np.font.color.rgb = accent

                ft = slide.shapes.add_textbox(Inches(0.75), Inches(7.02), Inches(11.8), Inches(0.35))
                fp = ft.text_frame.paragraphs[0]
                fp.text = f"{deck_title}   |   Slide {idx}"
                fp.font.name = "Calibri"
                fp.font.size = Pt(11)
                fp.font.color.rgb = muted

            for idx, spec in enumerate(slides_data, start=1):
                slide = prs.slides.add_slide(blank)
                s_title = str(spec.get("title", f"Slide {idx}"))
                layout = str(spec.get("layout", "cards")).lower()
                add_header_footer(slide, s_title, idx)

                if layout == "table" and spec.get("headers") and spec.get("rows"):
                    headers = [str(h) for h in spec["headers"]]
                    rows_data = [[str(c) for c in r] for r in spec["rows"][:6]]
                    n_rows = len(rows_data) + 1
                    n_cols = len(headers)
                    tbl_shape = slide.shapes.add_table(
                        n_rows, n_cols, Inches(0.75), Inches(1.65), Inches(11.83), Inches(min(4.9, 0.72 * n_rows))
                    )
                    tbl = tbl_shape.table
                    for c_idx, h_text in enumerate(headers):
                        cell = tbl.cell(0, c_idx)
                        cell.fill.solid()
                        cell.fill.fore_color.rgb = navy
                        cp = cell.text_frame.paragraphs[0]
                        cp.text = h_text
                        cp.font.name = "Calibri"
                        cp.font.size = Pt(16)
                        cp.font.bold = True
                        cp.font.color.rgb = white
                    for r_idx, r_vals in enumerate(rows_data, start=1):
                        for c_idx in range(n_cols):
                            val = r_vals[c_idx] if c_idx < len(r_vals) else ""
                            cell = tbl.cell(r_idx, c_idx)
                            cell.fill.solid()
                            cell.fill.fore_color.rgb = white if r_idx % 2 == 1 else soft_blue
                            cp = cell.text_frame.paragraphs[0]
                            cp.text = val
                            cp.font.name = "Calibri"
                            cp.font.size = Pt(14.5)
                            cp.font.bold = (c_idx == 0)
                            cp.font.color.rgb = slate

                elif layout == "process":
                    steps = [str(x) for x in spec.get("items", [])][:5] or ["Step 1"]
                    n = len(steps)
                    margin_x = Inches(0.7)
                    gap = Inches(0.32)
                    total_w = Inches(13.333) - margin_x * 2 - gap * (n - 1)
                    step_w = total_w / n
                    for s_i, s_text in enumerate(steps):
                        x = margin_x + s_i * (step_w + gap)
                        y = Inches(1.85)
                        h = Inches(4.55)
                        box = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, x, y, step_w, h)
                        box.fill.solid()
                        box.fill.fore_color.rgb = white
                        box.line.color.rgb = border
                        box.adjustments[0] = 0.06

                        hdr_pill = slide.shapes.add_shape(
                            MSO_SHAPE.ROUNDED_RECTANGLE, x + Inches(0.22), y + Inches(0.28), Inches(1.15), Inches(0.42)
                        )
                        hdr_pill.fill.solid()
                        hdr_pill.fill.fore_color.rgb = accent_blue if s_i % 2 == 0 else accent_alt
                        hdr_pill.line.fill.background()
                        hdr_pill.adjustments[0] = 0.5
                        hp = hdr_pill.text_frame.paragraphs[0]
                        hp.text = f"STEP {s_i + 1}"
                        hp.alignment = PP_ALIGN.CENTER
                        hp.font.name = "Calibri"
                        hp.font.size = Pt(12)
                        hp.font.bold = True
                        hp.font.color.rgb = white

                        tb = slide.shapes.add_textbox(x + Inches(0.22), y + Inches(0.9), step_w - Inches(0.44), h - Inches(1.15))
                        tb.text_frame.word_wrap = True
                        tp = tb.text_frame.paragraphs[0]
                        tp.text = s_text
                        tp.font.name = "Calibri"
                        tp.font.size = Pt(16)
                        tp.font.color.rgb = slate

                        if s_i < n - 1:
                            arr = slide.shapes.add_shape(
                                MSO_SHAPE.RIGHT_ARROW, x + step_w + Inches(0.05), y + Inches(2.05), Inches(0.22), Inches(0.35)
                            )
                            arr.fill.solid()
                            arr.fill.fore_color.rgb = accent_blue
                            arr.line.fill.background()

                elif layout == "split":
                    callout = str(spec.get("callout", ""))
                    items = [str(x) for x in spec.get("items", [])][:5]
                    img_p = str(spec.get("image_path", ""))

                    # Left panel: Image or Callout Card
                    left_card = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.75), Inches(1.65), Inches(5.0), Inches(5.0))
                    left_card.fill.solid()
                    left_card.fill.fore_color.rgb = navy
                    left_card.line.fill.background()
                    left_card.adjustments[0] = 0.05

                    if img_p and Path(img_p).expanduser().exists():
                        slide.shapes.add_picture(str(Path(img_p).expanduser()), Inches(0.95), Inches(1.85), width=Inches(4.6))
                    else:
                        badge = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(1.1), Inches(2.05), Inches(1.75), Inches(0.4))
                        badge.fill.solid()
                        badge.fill.fore_color.rgb = accent_blue
                        badge.line.fill.background()
                        badge.adjustments[0] = 0.5
                        bp = badge.text_frame.paragraphs[0]
                        bp.text = "KEY INSIGHT"
                        bp.alignment = PP_ALIGN.CENTER
                        bp.font.name = "Calibri"
                        bp.font.size = Pt(12)
                        bp.font.bold = True
                        bp.font.color.rgb = white

                        cb = slide.shapes.add_textbox(Inches(1.1), Inches(2.7), Inches(4.3), Inches(3.5))
                        cb.text_frame.word_wrap = True
                        cp = cb.text_frame.paragraphs[0]
                        cp.text = callout or (items[0] if items else "")
                        cp.font.name = "Calibri"
                        cp.font.size = Pt(22)
                        cp.font.bold = True
                        cp.font.color.rgb = white

                    # Right panel: Bullets
                    right_card = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(6.05), Inches(1.65), Inches(6.53), Inches(5.0))
                    right_card.fill.solid()
                    right_card.fill.fore_color.rgb = white
                    right_card.line.color.rgb = border
                    right_card.adjustments[0] = 0.05

                    rb = slide.shapes.add_textbox(Inches(6.4), Inches(1.95), Inches(5.85), Inches(4.4))
                    rb.text_frame.word_wrap = True
                    for b_i, b_text in enumerate(items):
                        bp = rb.text_frame.paragraphs[0] if b_i == 0 else rb.text_frame.add_paragraph()
                        bp.text = f"•  {b_text}"
                        bp.space_after = Pt(14)
                        bp.font.name = "Calibri"
                        bp.font.size = Pt(17.5)
                        bp.font.color.rgb = slate

                else:
                    points = [str(x) for x in spec.get("items", [])][:4] or ["Key point"]
                    cols = 2 if len(points) >= 2 else 1
                    rows = math.ceil(len(points) / cols)
                    margin_x = Inches(0.75)
                    gap_x, gap_y = Inches(0.4), Inches(0.35)
                    start_y = Inches(1.65)
                    avail_w = Inches(13.333) - margin_x * 2 - gap_x * (cols - 1)
                    avail_h = Inches(6.75) - start_y - gap_y * (rows - 1)
                    card_w, card_h = avail_w / cols, avail_h / rows

                    for p_idx, p_text in enumerate(points):
                        r, c = p_idx // cols, p_idx % cols
                        x = margin_x + c * (card_w + gap_x)
                        y = start_y + r * (card_h + gap_y)

                        card = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, x, y, card_w, card_h)
                        card.fill.solid()
                        card.fill.fore_color.rgb = white
                        card.line.color.rgb = border
                        card.adjustments[0] = 0.06

                        top_bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, x, y, card_w, Inches(0.1))
                        top_bar.fill.solid()
                        top_bar.fill.fore_color.rgb = accent if p_idx % 2 == 0 else accent_alt
                        top_bar.line.fill.background()

                        badge = slide.shapes.add_shape(MSO_SHAPE.OVAL, x + Inches(0.3), y + Inches(0.3), Inches(0.55), Inches(0.55))
                        badge.fill.solid()
                        badge.fill.fore_color.rgb = navy
                        badge.line.fill.background()
                        bp = badge.text_frame.paragraphs[0]
                        bp.text = str(p_idx + 1)
                        bp.alignment = PP_ALIGN.CENTER
                        bp.font.name = "Calibri"
                        bp.font.size = Pt(16)
                        bp.font.bold = True
                        bp.font.color.rgb = accent

                        c_box = slide.shapes.add_textbox(
                            x + Inches(0.3), y + Inches(1.0), card_w - Inches(0.6), card_h - Inches(1.2)
                        )
                        c_box.text_frame.word_wrap = True
                        cp = c_box.text_frame.paragraphs[0]
                        cp.text = p_text
                        cp.font.name = "Calibri"
                        cp.font.size = Pt(18)
                        cp.font.color.rgb = slate

            # Closing Slide
            closing = prs.slides.add_slide(blank)
            closing.background.fill.solid()
            closing.background.fill.fore_color.rgb = navy

            ring = closing.shapes.add_shape(MSO_SHAPE.OVAL, Inches(4.9), Inches(1.4), Inches(3.5), Inches(3.5))
            ring.fill.solid()
            ring.fill.fore_color.rgb = card_dark
            ring.line.color.rgb = accent
            ring.line.width = Pt(2)

            end_box = closing.shapes.add_textbox(Inches(1.5), Inches(2.7), Inches(10.333), Inches(1.2))
            ep = end_box.text_frame.paragraphs[0]
            ep.text = "Thank You"
            ep.alignment = PP_ALIGN.CENTER
            ep.font.name = "Calibri"
            ep.font.size = Pt(48)
            ep.font.bold = True
            ep.font.color.rgb = white

            prs.save(str(out_path))
            return f"Created multi-layout PowerPoint at: {out_path}"
        except Exception as exc:
            err_msg = f"PowerPoint creation failed: {exc}"
            print(f"[Debug] {err_msg}")
            return err_msg

    return [
        get_current_time,
        search_web,
        search_images,
        save_memory,
        search_documents,
        generate_image,
        create_pdf,
        create_powerpoint,
    ]


class AssistantEngine:
    def __init__(self) -> None:
        gemini_key, hf_token = load_keys()
        self.client = genai.Client(api_key=gemini_key)
        self.store = MemoryStore(DB_FILE)
        self.tools = build_tools(self.store, hf_token)

    def _extract_attachment_text(self, raw_bytes: bytes, filename: str) -> str:
        ext = Path(filename or "file.txt").suffix.lower()
        if ext == ".pdf":
            with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
                tmp.write(raw_bytes)
                tmp_path = Path(tmp.name)
            try:
                reader = PdfReader(str(tmp_path))
                text = "\n".join(page.extract_text() or "" for page in reader.pages)
                self.store.ingest_file(str(tmp_path))
                return text.strip()
            finally:
                tmp_path.unlink(missing_ok=True)
        if ext in (".xlsx", ".xlsm"):
            try:
                import openpyxl
                import io
                wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True)
                parts = []
                for name in wb.sheetnames[:5]:
                    ws = wb[name]
                    rows = []
                    for row in list(ws.iter_rows(values_only=True))[:100]:
                        if any(c is not None for c in row):
                            rows.append(" | ".join("" if c is None else str(c) for c in row))
                    if rows:
                        parts.append(f"Sheet: {name}\n" + "\n".join(rows))
                return "\n\n".join(parts).strip()
            except ImportError:
                return "[Excel file attached. Run `py -m pip install openpyxl` on your laptop to read .xlsx rows.]"
            except Exception as exc:
                return f"[Could not read Excel file: {exc}]"
        return raw_bytes.decode("utf-8", errors="ignore").strip()

    def ask(
        self,
        user_input: str,
        conversation_id: int | None = None,
        attachment_base64: str | None = None,
        attachment_mime: str | None = None,
        attachment_name: str | None = None,
    ) -> tuple[str, int, str]:
        if conversation_id is None or self.store.get_conversation(conversation_id) is None:
            conv = self.store.create_conversation("New Chat")
            conversation_id = conv["id"]
            conv_title = conv["title"]
        else:
            conv_title = self.store.get_conversation(conversation_id)["title"]

        # Auto-name a new chat from its first user message
        existing_msgs = self.store.get_conversation_messages(conversation_id)
        if not existing_msgs and conv_title == "New Chat":
            snippet = " ".join(user_input.strip().split())
            conv_title = (snippet[:42] + "...") if len(snippet) > 45 else (snippet or "New Chat")
            self.store.update_conversation_title(conversation_id, conv_title)

        memories = self.store.list_memories()
        mem_text = "\n".join(f"- {m}" for m in memories) if memories else "None yet."
        other_chats = self.store.recent_other_chat_titles(conversation_id, limit=5)
        other_chats_text = ", ".join(other_chats) if other_chats else "None yet."

        today_str = datetime.now(timezone.utc).strftime("%B %d, %Y")
        system_prompt = (
            f"Today's date is {today_str} (UTC). Always use live `search_web` results for current officeholders, news, prices, or events after 2025.\n"
            "You are GOOGLY, a brilliant, warm, and adaptable personal AI assistant. "
            "Match the user's tone and relationship style naturally: if they are formal and respectful, be polite and respectful; "
            "if they talk casually like a friend, bro, or bhai, match that friendly warmth naturally while staying helpful and accurate.\n"
            "Tools & behavior:\n"
            "- Understand every query in detail and search the web thoroughly with `search_web` (multiple queries if needed) for current facts or research.\n"
            "- Use `search_documents` whenever the user asks about uploaded files.\n"
            "- Use `save_memory` when the user shares preferences, goals, or personal facts worth remembering across ALL chats.\n"
            "- Use `search_images` when the user asks to show, find, or see real photos/images of people, places, or things from the web. Paste the exact returned !" + "[title](url) image links verbatim in your reply — never replace them with webpage or category links.\n"
            "- Always write math formulas in clean plain-text Unicode (e.g., V = πr²h, A = 2πrh + 2πr², O(n²)) — never use raw LaTeX like $...$, $$...$$, or \\pi.\n"
            "- In normal chat replies, never output Markdown pipe tables (| col | col |) or | :--- | separators — use clean labeled bullet points instead. Reserve Markdown tables only for `create_pdf`.\n"
            "- For people, places, or alternate names/aliases, if live web results are sparse, answer confidently from Wikipedia snippets and established general knowledge without needless apologies.\n"
            "- Use `generate_image` when the user asks to create, draw, or generate a picture or image.\n"
            "- Use `create_pdf` with rich structure: '## Section' headings, '### Subheadings', Markdown tables ('| Col | Col |'), '**bold**' lead-ins, '- bullets', '```code/formulas```', and '> Key takeaway' callout boxes (and optionally generate a diagram with `generate_image` first and pass its path as `image_path`!) when asked for high-quality PDFs.\n"
            "- Use `create_powerpoint` with a JSON array of varied slide layouts ('cards', 'process', 'table', and 'split')—never repeat the same layout on every slide or repeat the slide title as a bullet!\n\n"
            f"Remembered facts about the user (shared across all chats):\n{mem_text}\n\n"
            f"Recent other chat topics with the user: {other_chats_text}"
        )

        history = [
            types.Content(
                role="model" if m["role"] == "assistant" else "user",
                parts=[types.Part.from_text(text=m["content"])],
            )
            for m in self.store.recent_messages(limit=20, conversation_id=conversation_id)
        ]

        try:
            chat = self.client.chats.create(
                model=MODEL_NAME,
                history=history,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    tools=self.tools,
                    temperature=0.7,
                ),
            )
            import time
            message_parts: list = []
            prompt_text = user_input.strip() or f"Analyze this attached file: {attachment_name or 'attachment'}"
            saved_user_label = user_input.strip()

            if attachment_base64:
                import base64
                raw_bytes = base64.b64decode(attachment_base64)
                mime = (attachment_mime or "application/octet-stream").strip()
                fname = (attachment_name or "attachment").strip()
                saved_user_label = f"[Attached: {fname}]\n{prompt_text}" if user_input.strip() else f"[Attached: {fname}]"

                if mime.startswith("image/") or mime == "application/pdf" or fname.lower().endswith(".pdf"):
                    part_mime = "application/pdf" if (mime == "application/pdf" or fname.lower().endswith(".pdf")) else mime
                    message_parts.append(types.Part.from_bytes(data=raw_bytes, mime_type=part_mime))
                    message_parts.append(types.Part.from_text(text=f"Attached file: {fname}\n\n{prompt_text}"))
                else:
                    extracted = self._extract_attachment_text(raw_bytes, fname)
                    if len(extracted) > 12000:
                        extracted = extracted[:12000] + "\n... [truncated — ask follow-up questions to search more]"
                    combined = f"Attached file '{fname}':\n\n{extracted}\n\nUser request: {prompt_text}"
                    message_parts.append(types.Part.from_text(text=combined))
            else:
                message_parts.append(types.Part.from_text(text=prompt_text))

            for _attempt in range(3):
                try:
                    resp = chat.send_message(message_parts)
                    break
                except Exception as _exc:
                    if ("503" in str(_exc) or "UNAVAILABLE" in str(_exc)) and _attempt < 2:
                        time.sleep(2)
                    else:
                        raise
            reply = resp.text or "(Done)"
        except Exception as exc:
            reply = f"Error: {exc}"

        self.store.add_message("user", locals().get("saved_user_label") or user_input, conversation_id=conversation_id)
        self.store.add_message("assistant", reply, conversation_id=conversation_id)
        return reply, conversation_id, conv_title


def run_cli() -> None:
    engine = AssistantEngine()
    cli_conv_id = engine.store.create_conversation("CLI Chat")["id"]
    print("Your Personal AI Assistant (Pro) is ready!")
    print("Commands:")
    print("  /upload C:\\path\\to\\file.pdf   -> Load a PDF or text file")
    print("  /new                            -> Start a new chat")
    print("  /quit                           -> Exit\n")

    while True:
        try:
            user_input = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")
            break

        if not user_input:
            continue
        if user_input.lower() == "/quit":
            break
        if user_input.lower() == "/new":
            cli_conv_id = engine.store.create_conversation("New Chat")["id"]
            print("Started a new chat! (Your saved memories are still remembered.)\n")
            continue
        if user_input.lower().startswith("/upload "):
            print(engine.store.ingest_file(user_input[8:].strip()) + "\n")
            continue

        reply, cli_conv_id, _ = engine.ask(user_input, conversation_id=cli_conv_id)
        print(f"\nAssistant: {reply}\n")


def run_server() -> None:
    import secrets
    import uvicorn
    from fastapi import Depends, Header

    server_token = os.environ.get("GOOGLY_API_KEY", "").strip() or ("" if os.environ.get("RENDER") else load_or_create_server_token())
    engine = AssistantEngine()
    app = FastAPI(title="Personal AI Assistant API", version="2.0.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[],
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type", "X-Googly-Key"],
    )

    def verify_key(x_googly_key: str = Header(default="")) -> None:
        if server_token and not secrets.compare_digest(x_googly_key, server_token):
            raise HTTPException(status_code=401, detail="Unauthorized: invalid or missing server password.")

    if server_token:
        print("\n" + "=" * 54)
        print("  GOOGLY Server Password (keep private!):")
        print(f"  {server_token}")
        print("=" * 54 + "\n")

    class ChatRequest(BaseModel):
        message: str = ""
        conversation_id: int | None = None
        attachment_base64: str | None = None
        attachment_mime: str | None = None
        attachment_name: str | None = None

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/conversations", dependencies=[Depends(verify_key)])
    def list_conversations() -> dict:
        return {"conversations": engine.store.list_conversations()}

    @app.post("/conversations", dependencies=[Depends(verify_key)])
    def create_conversation() -> dict:
        return engine.store.create_conversation("New Chat")

    @app.get("/conversations/{conversation_id}/messages", dependencies=[Depends(verify_key)])
    def get_conversation_messages(conversation_id: int) -> dict:
        if engine.store.get_conversation(conversation_id) is None:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        return {"messages": engine.store.get_conversation_messages(conversation_id)}

    @app.delete("/conversations/{conversation_id}", dependencies=[Depends(verify_key)])
    def delete_conversation(conversation_id: int) -> dict:
        deleted = engine.store.delete_conversation(conversation_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        return {"deleted": True}

    @app.get("/memories", dependencies=[Depends(verify_key)])
    def get_memories() -> dict:
        return {"memories": engine.store.list_memories()}

    @app.post("/chat", dependencies=[Depends(verify_key)])
    def chat(req: ChatRequest) -> dict:
        if not req.message.strip() and not req.attachment_base64:
            raise HTTPException(status_code=400, detail="Message or attachment is required.")
        reply, conv_id, title = engine.ask(
            req.message,
            conversation_id=req.conversation_id,
            attachment_base64=req.attachment_base64,
            attachment_mime=req.attachment_mime,
            attachment_name=req.attachment_name,
        )
        return {"reply": reply, "conversation_id": conv_id, "title": title}

    @app.post("/upload", dependencies=[Depends(verify_key)])
    async def upload(file: UploadFile = File(...)) -> dict[str, str]:
        suffix = Path(file.filename or "doc.txt").suffix
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp.write(await file.read())
            tmp_path = Path(tmp.name)
        try:
            msg = engine.store.ingest_file(str(tmp_path))
            return {"status": msg}
        finally:
            tmp_path.unlink(missing_ok=True)

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))

if __name__ == "__main__":
    if "--server" in sys.argv:
        run_server()
    else:
        run_cli()
