# 02 -- Detailed System Design

## 1. Directory & Artifact Layout
```text
workspace/
|-- GEMINI.md                  # Root agent instructions for Antigravity IDE/CLI
|-- .recall/                   # RECALL v3.1.4 persistent memory & session logs
|   |-- MEMORY.md              # Durable channel preferences, hardware constraints, rules
|   |-- DECISIONS.md           # Architectural & operational decisions log
|   |-- REJECTED_PATTERNS.md   # Lessons learned from rejected clips (synced with style.md)
|   +-- SESSION_LOG.md         # Chronological handoff notes between Antigravity sessions
|-- docs/                      # Complete engineering & operational documentation
|-- scripts/                   # PowerShell convenience wrappers for Windows
+-- clipper/                   # Core Python execution package
    |-- AGENTS.md              # Strict safety & execution rules for coding/picking agents
    |-- README.md              # Quick-start CLI reference
    |-- clipper.py             # Single-file stdlib CLI & media orchestrator
    |-- upload.py              # YouTube Data API v3 resumable uploader
    |-- config.json            # Runtime tuning parameters
    |-- schema.sql             # SQLite WAL database schema
    |-- style.md               # Editorial style guide injected into LLM prompts
    |-- test_clipper.py        # Offline integration & FFmpeg self-test
    |-- clips.db               # SQLite state database (created on first run)
    |-- heavy.lock             # OS-level exclusive lock file for CPU-heavy tasks
    |-- client_secret.json     # Google OAuth Desktop credentials (gitignored/never read by AI)
    |-- token.json             # Cached OAuth refresh token (gitignored/never read by AI)
    +-- work/
        +-- src<id>/
            |-- transcript.json        # Normalized [[start_s, end_s, text], ...]
            |-- prompt<N>.txt          # Chunked LLM prompts (when running without --api)
            |-- picks<N>.json          # Agent-generated pick JSON arrays
            |-- raw<clip_id>.mp4       # Downloaded source slice (with pad_s buffer)
            |-- cap<clip_id>.ass       # Generated SubStation Alpha v4+ subtitle file
            |-- clip<clip_id>.mp4      # Final 720x1280 rendered vertical short
            +-- live/                  # Live stream .ts segments & segments<run>.csv
```

## 2. Database Schema & Clip State Machine (`clips.db`)
SQLite runs in `WAL` mode (`PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;`).

### Tables
- **`sources`**: Tracks ingested VODs, live streams, and registered `.ts` segment files.
  - Deduplication key: `extractor_key:video_id` for URLs, `file:<sha256>` for local files.
- **`clips`**: Tracks every candidate, rendered, approved, rejected, and uploaded short.
  - Integrity constraints: `CHECK (end_s > start_s)`, `UNIQUE (source_id, start_s, end_s)`, `UNIQUE(sha256)`, `UNIQUE(youtube_id)`.

### Clip Lifecycle State Machine
```text
  [picked] --(fetch section)--> [fetched] --(ffmpeg render)--> [rendered]
     |                             |                              |
     +----------(error)------------+----------(error)-------------+--> [failed]
                                                                          |
  [rendered] <--(OpenShot: clipper.py replace <id> <file>)----------------+
     |
     +--(human: clipper.py reject <id>)------------------------------> [rejected]
     |
     +--(human: clipper.py approve <id> [--at UTC])------------------> [approved]
                                                                          |
                                                    (upload.py: claim())  v
  [uploaded] <--(YouTube API returns video ID)----------------------- [uploading]
                                                                          |
                                         (network crash / unknown state)  v
                                                                 [stuck: uploading]
                                                                   |-- resolve --youtube-id ID --> [uploaded]
                                                                   +-- resolve --retry ----------> [approved]
```

## 3. Media Processing Pipeline Design

### A. Transcript Ingestion (`subs` vs. `transcribe`)
1. **VOD Subtitles (`cmd_subs`):** Runs `yt-dlp --skip-download --write-subs --write-auto-subs --sub-format json3`. `parse_json3()` extracts word-level `tStartMs + tOffsetMs` timestamps, caps maximum word duration at `1.2s`, clamps overlapping auto-caption boundaries, and `group()` merges words into readable captions (`max_words=4`, `max_gap=0.8s`, `max_dur=2.5s`).
2. **Local/Live Audio (`cmd_transcribe`):** Uses a local file, a URL source's existing `audio.wav`, or downloads bestaudio once (`work/src<id>/audio.m4a`). Extracts mono 16 kHz WAV via FFmpeg and runs `whisper.cpp` (`-ml 28 -sow -osrt`) with `threads: 4`, deleting the temporary `.wav` afterward to save disk space. This is the fallback when YouTube captions return HTTP 429.

### B. Chunked Highlight Picking (`cmd_pick`)
- Splits transcripts into **30-minute windows (`span=1800s`) with 1-minute overlap (`over=60s`)** so long streams never exceed context limits.
- Injects existing `start_s-end_s` ranges and `style.md` rules into the prompt, treating `<transcript>` strictly as untrusted data.
- Supports two execution modes:
  - **Agentic Mode (Default / Zero API Cost):** Writes `work/src<id>/prompt<N>.txt` so Antigravity IDE/CLI (using your Gemini Pro subscription) can generate `picks<N>.json` and load it via `--load`.
  - **Direct API Mode (`--api`):** Calls Gemini REST API (`gemini_model` in `config.json`) with `responseMimeType: application/json`.

### C. Targeted Section Download & Vertical Render (`cmd_render`)
1. **Targeted Fetch (`fetch`):** Downloads `[start_s - pad_s, end_s + pad_s]` (`pad_s = 2.0s`) at `<= 720p` using `yt-dlp --download-sections --force-keyframes-at-cuts`. Uses `fetch.concurrent_fragments` (4) + retries, prefers H.264/AVC1 sources for cheap decode, and re-encodes cuts with fast `libx264 -preset ultrafast -crf 16` (or NVENC when present). A previously fetched `raw<id>.mp4` is reused instead of re-downloaded.
2. **ASS Subtitle Generation (`write_ass`):**
   - `Hook` style: Top-center (`Alignment=8`, `MarginV=H//10`), yellow (`&H0000FFFF`), shown for `0.0s` to `min(3.0s, duration)`.
   - `Cap` style: Bottom-third (`Alignment=2`, `MarginV=H//4`), bold white (`&H00FFFFFF`) with 4px black outline.
   - Sanitizes `\`, `{`, `}` characters to prevent ASS override-tag injection.
3. **FFmpeg Content-Aware Composition (`framing.py` + `render`):**
   - **Shared Detection & Tracking Engine (`clipper/framing.py`):** Samples frames at `sample_fps` (`2.0 fps` on 4 CPU cores) and `analysis_width` (`480`), runs lightweight YuNet (`face_detection_yunet_2023mar.onnx`) via OpenCV, tracks faces with IoU/centroid association, filters static corner avatars, preserves forehead headroom and chin bounds, interpolates detection gaps, and smooths trajectories (deadband + EMA + velocity cap) exported to FFmpeg `sendcmd`. If `framing.py` fails (for example OpenCV is missing), `clipper.py` logs a note and falls back to static `crop` instead of failing the render.
   - **`standard` mode (Default):** Dynamic face-aware `9:16` crop tracking the primary speaker. Falls back to static `crop`/`blur` when `content_mode: "static"`.
   - **`podcast` mode:** Merges fragmented speaker tracks spatially; stacks Speaker 1 (upper half) and Speaker 2 (lower half) with independent aspect-safe crops (`split_ratio: 0.5`), falls back to `standard` when `<= 1` speaker is detected, and ranks `> 2` speakers via visual mouth/motion activity (exposing the no-diarization limitation).
   - **`gaming` mode:** Keeps gameplay primary (`contain` over blurred canvas or `fill` crop) with a face-aware rounded-corner PiP webcam overlay (`pip_position`, `pip_size`, `pip_radius`, `pip_border_px`/`color`). Supports embedded corner webcams (repositioned via `delogo` without duplication) and separate webcam files with manual or audio-envelope cross-correlation `sync_offset_s`.
4. **Audio & Container Standards:**
   - Loudness normalization: `loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000`
   - Video/Audio codecs: `encoder: "auto"` tries `h264_nvenc -preset p4 -rc vbr -cq 21 -pix_fmt yuv420p` and falls back to `libx264 -preset veryfast -crf 21 -pix_fmt yuv420p -threads 4` (GT 710 has no usable NVENC), `aac -b:a 128k`, `-movflags +faststart`.