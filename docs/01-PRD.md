# 01 -- Product Requirements Document (PRD)

## 1. Product Overview
**Clipper** is a lightweight, deterministic, single-job video clipping and publishing system built for low-RAM Windows desktops (**Intel Core i3-9100F @ 3.60 GHz, 8 GB DDR4 RAM, 512 GB SSD, NVIDIA GeForce GT 710 2 GB**). It ingests both **posted video links (VODs)** and **live streams**, identifies self-contained short-form highlights (`15-60s`), renders `9:16` vertical clips (`720x1280`) with burned-in captions and loudness normalization, enforces a mandatory human approval gate, and publishes scheduled private/unlisted clips to YouTube.

## 2. Target Environment & Constraints
| Constraint | Specification | Engineering Impact |
| :--- | :--- | :--- |
| **Processor** | Intel Core i3-9100F @ 3.60 GHz (4C/4T) | `threads: 4` for FFmpeg filters / `whisper.cpp` / `libx264` fallback at `BELOW_NORMAL_PRIORITY_CLASS`. |
| **Memory** | 8 GB DDR4 | Zero Docker Desktop, zero local LLMs, zero background workers. Standard-library Python (`clipper.py`) + sequential execution enforced via `heavy.lock`; `ggml-base` is the practical Whisper ceiling. |
| **Graphics** | NVIDIA GeForce GT 710 2 GB | No usable NVENC; `encoder: "auto"` probes once and falls back to `libx264 -preset veryfast -crf 21`. |
| **Storage** | 512 GB SSD (`min_free_gb: 10`) | Sequential I/O for `.ts` live segments and targeted section downloads (`yt-dlp --download-sections`). |

## 3. Core User Stories
- **US-01 (VOD Ingestion & Clipping):** As a creator, I can register a posted video URL, extract its transcript, select high-retention 15-60s moments via Antigravity or Gemini API, and render vertical `9:16` clips without downloading the entire source video.
- **US-02 (Live Stream Capture & Clipping):** As a creator, I can record a live broadcast into rolling 10-minute `.ts` segments (`segment_s: 600`) with near-zero CPU load (`-c copy`) while concurrently processing finished segments in a second terminal.
- **US-03 (Visual & Caption Consistency):** As a creator, every rendered clip automatically receives `720x1280` vertical framing (`crop` or `blur`), EBU R128 loudness normalization (`-14 LUFS`), a 3-second top hook overlay, and bottom-third `.ass` subtitles.
- **US-04 (Manual Polish in OpenShot):** As a creator, I can open a raw or rendered clip in OpenShot, export a tweaked version, and register it via `replace` without breaking SHA-256 integrity checks or duplicate prevention.
- **US-05 (Human-Gated Publishing):** As a creator, no clip can ever be approved or uploaded automatically by an AI agent; every clip requires explicit CLI approval (`approve <id> --at <UTC>`) before `upload.py` sends it as `private` (with optional scheduled `publishAt`).
- **US-06 (Persistent Learning Across Sessions):** As a creator, style rules, rejected clip patterns, and operational decisions persist across Antigravity sessions via `clipper/style.md` and `.recall/` memory files.

## 4. Functional Requirements
1. **Idempotent Source Registration:** Deduplicate sources by `extractor_key:video_id` (URLs) or `file:<sha256>` (local live segments).
2. **Transcript Normalization:** Parse YouTube `json3` word-level captions into grouped phrases (`<= 4 words`, `<= 2.5s`) or convert `whisper.cpp` `.srt` output into a unified `transcript.json` format (`[[start_s, end_s, text], ...]`).
3. **Overlap & Duration Guardrails:** Reject candidate picks outside `[min_len, max_len]` (`15-60s`) or exceeding `max_overlap` (`0.40`) with existing clips on the same source.
4. **Atomic File & DB Transitions:** Write renders to `.part.mp4` before atomic `os.replace()` to `clip<id>.mp4`; claim uploads atomically (`approved -> uploading`) to prevent double-posting.
5. **Safe Crash Recovery:** If `upload.py` terminates mid-transfer, leave the clip in `uploading` state and block automatic retries until the operator resolves it via YouTube Studio (`resolve --youtube-id` or `resolve --retry`).

## 5. Non-Goals (Explicitly Out of Scope)
- Real-time neural face tracking or OpenCV frame-by-frame analysis (too heavy for i3-9100F).
- Live chat spike scraping or multi-channel parallel scraping daemons.
- Automatic `public` publishing without human review.
- Running local LLMs (Ollama) or Dockerized microservices on the 8 GB host.

## 6. Success Metrics
- **Memory Ceiling:** Peak RSS of `clipper.py` + `yt-dlp` + `ffmpeg` stays comfortably within the 8 GB Windows host alongside Antigravity IDE.
- **Zero Duplicate Uploads:** 0% duplicate uploads enforced by SQLite `UNIQUE` constraints (`(source_id, start_s, end_s)`, `sha256`, `youtube_id`) and atomic status claims.
- **Desktop Responsiveness:** Windows UI remains responsive during renders due to `BELOW_NORMAL_PRIORITY_CLASS` and `threads: 3`.