# 04 -- System Architecture

## 1. Architectural Principles
1. **Single-Process, Zero-Daemon Design:** No background web servers, message brokers, or Docker containers consume idle RAM on your 8 GB Windows system. State persists on disk in SQLite (`clips.db`) and Markdown (`.recall/`).
2. **Hardware-Matched Execution:**
   - **Network/IO Bound (`yt-dlp`):** Downloads metadata/subtitles first; fetches video only for approved candidate time windows (`--download-sections`).
   - **Compute Bound (`ffmpeg` / `whisper.cpp`):** Serialized behind an OS file lock (`heavy.lock` via `msvcrt.locking`), using `libx264` (`encoder: "auto"` falls back on the GT 710) with `threads: 4` at `BELOW_NORMAL_PRIORITY_CLASS`.
   - **Reasoning Bound (LLM Picking):** Executed either inside Antigravity IDE/CLI (using Gemini Pro) or via lightweight HTTPS REST calls (`urllib.request`).
3. **Defense-in-Depth Security & Safety:**
   - **Prompt Injection Isolation:** Video transcripts, titles, and chat logs are wrapped in `<transcript>` tags with explicit system instructions to ignore directives inside video text.
   - **Human-in-the-Loop Gate:** `AGENTS.md` strictly forbids AI agents from executing `approve` or `upload.py`.
   - **Credential Isolation:** `client_secret.json`, `token.json`, and `GEMINI_API_KEY` are never read, printed, or committed by agents.

## 2. End-to-End Component Diagram
```text
+------------------------------------------------------------------------------+
|                        ANTIGRAVITY IDE & CLI + SUPERPOWERS                   |
|  Reads: GEMINI.md, clipper/AGENTS.md, clipper/style.md, .recall/MEMORY.md    |
|  Writes: work/src<id>/picks<N>.json, .recall/SESSION_LOG.md, style.md        |
+--------------------------------------+---------------------------------------+
                                       | invokes CLI commands
                                       v
+------------------------------------------------------------------------------+
|                     CLIPPER ORCHESTRATOR (clipper/clipper.py)                |
|  * Standard-library Python 3.12 (zero third-party pip deps for core CLI)     |
|  * OS Mutex: heavy.lock (msvcrt.locking) prevents concurrent FFmpeg/Whisper  |
|  * Priority: BELOW_NORMAL_PRIORITY_CLASS keeps Windows desktop responsive    |
+-------+------------------------------+------------------------------+--------+
        |                              |                              |
        v                              v                              v
+---------------+            +-------------------+            +----------------+
|  INGESTION    |            |  STATE & MEMORY   |            | MEDIA RENDER   |
|  * yt-dlp     |            |  * SQLite WAL     |            | * FFmpeg x264  |
|  * Deno JS    |            |    (clips.db)     |            | * libass (.ass)|
|  * whisper.cpp|            |  * RECALL (.md)   |            | * OpenShot     |
+---------------+            +---------+---------+            +-------+--------+
                                       |                              |
                                       +--------------+---------------+
                                                      v
                                    +-----------------------------------+
                                    |  PUBLISHING (clipper/upload.py)   |
                                    |  * Human-approved clips only      |
                                    |  * SHA-256 tamper verification    |
                                    |  * YouTube Data API v3 (OAuth)    |
                                    |  * Private + scheduled publish    |
                                    +-----------------------------------+
```

## 3. Data Flow & Storage Lifecycle
1. **Metadata Phase (`< 5 MB` disk):** `add` + `subs` stores row in `sources` and writes `transcript.json`.
2. **Selection Phase (`< 1 MB` disk):** `pick` writes `prompt<N>.txt` -> agent/API produces `picks<N>.json` -> `clips` rows inserted with `status='picked'`.
3. **Materialization Phase (`~15-40 MB` per clip):** `render` downloads `raw<id>.mp4` (trimmed slice) and renders `clip<id>.mp4` (`720x1280` H.264/AAC), computing `sha256` and transitioning to `status='rendered'`.
4. **Publishing Phase:** `approve` sets `status='approved'` + `publish_at`; `upload.py` verifies `sha256`, atomically claims `status='uploading'`, performs 8 MB chunked resumable upload, and records `youtube_id` with `status='uploaded'`.