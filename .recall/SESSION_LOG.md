## 2026-12-03 — Windows Workspace Setup & Verification

### Verification Results
- **Hardware target:** Intel Core i3-9100F, 8 GB RAM, NVIDIA GeForce GT 710 (bypassed; CPU encoding).
- **Toolchain on PATH:**
  - `python`: Python 3.12.0 (`C:\Users\Kartik Singh\AppData\Local\Programs\Python\Python312\python.exe`) — already installed.
  - `yt-dlp`: 2026.11.23 (`yt-dlp.yt-dlp`) — installed via `winget`.
  - `deno`: 2.9.8 (`DenoLand.Deno`) — installed via `winget`.
  - `ffmpeg`: 9.1-full_build (`Gyan.FFmpeg`) — installed via `winget`.
  - FFmpeg capabilities verified: `ass` (`libass`) filter and `libx264` encoder both present.
  - Note: `scripts\bootstrap_windows.ps1` was not present in the repository; packages were installed directly with `winget`.
- **Config & Schema (`clipper/config.json`, `clipper/schema.sql`):**
  - Confirmed low-RAM single-job defaults: `preset: "veryfast"`, `threads: 3`, `frame_mode: "crop"`, `min_free_gb: 10`, `whisper_exe: ""`, `whisper_model: ""` (no Docker Desktop or local LLMs).
  - Confirmed SQLite WAL mode (`PRAGMA journal_mode=WAL;`) and `sources`/`clips` schema.
- **Offline Self-Test (`python test_clipper.py` from `clipper/`):**
  - Exited 0 with `ALL CHECKS PASSED`.
- **Secrets Check:**
  - `clipper/client_secret.json`: Not present (`False`).
  - `clipper/token.json`: Not present (`False`).

### Pending Manual Input & Next Steps
1. Restart your terminal/IDE if an existing shell doesn't yet see `yt-dlp`, `deno`, and `ffmpeg` on `PATH`.
2. For `upload.py` (optional until ready to upload): install `google-api-python-client` and `google-auth-oauthlib`, and save OAuth Desktop credentials to `clipper\client_secret.json`.
3. Only if recording live streams (`record` + `add-file`): configure `whisper_exe` and `whisper_model` in `clipper\config.json` (VODs use YouTube captions via `subs` and do not need Whisper).
4. First VOD command to run next (from `clipper/`): `python clipper.py add "<VOD_URL>"` followed by `python clipper.py subs 1`.

## 2026-12-08 — Audit, Hardening Fixes & Tooling Check

### Environment Check
- `yt-dlp`: Present (`2026.10.26` at `C:\Users\dipan\AppData\Local\Programs\Python\Python312\Scripts\yt-dlp.exe`).
- `ffmpeg`: Present (`Gyan.FFmpeg` 9.0.2).
- `python`: Present (`Python 3.12`).
- `deno`: Not found on `PATH` (needed for YouTube JS extraction in `yt-dlp`).
- `AutoClip`, `postiz`: Not installed / not present.
- `clipper/clips.db`: Not created yet.

### Changes Applied
- Hardened `clipper/clipper.py`:
  - `yt_dlp_cmd`: resolves `cookies_file` relative to `ROOT` and only passes `--cookies` when the file exists.
  - Added `--` end-of-options separator before URLs in `cmd_add`, `subs_cmd`, `fetch`, and `cmd_record`.
  - `subs_cmd`: omits `--sub-langs` when `sub_lang` is `"auto"` instead of passing literal `"auto"` to `yt-dlp`.
  - `cmd_transcribe`: checks `whisper_exe` and `whisper_model` file existence before running.
  - `build_prompt`: neutralizes `</transcript` inside caption text.
  - `ask_gemini` / `cmd_pick`: clean HTTP/URL error handling and JSON `list` validation.
  - `ass_text`: strips `\r` in addition to `\n`, `\`, `{`, `}`.
  - `cmd_record`: non-colliding `run_id` calculation.
  - `cmd_review` / `cmd_replace` / `cmd_resolve`: validates `--at` ISO-8601 UTC format, updates `updated_at`, and handles duplicate `sha256` in `cmd_replace`.
- Hardened `clipper/upload.py`: added `verify_clip_file()` to skip missing files gracefully instead of crashing.
- Added regression tests in `clipper/test_clipper.py`.
- Created missing `.recall/` files (`MEMORY.md`, `DECISIONS.md`, `REJECTED_PATTERNS.md`) and `scripts/` PowerShell wrappers (`bootstrap_windows.ps1`, `run_vod_pipeline.ps1`, `process_live_segment.ps1`).

### Hardware Upgrade & NVENC Enablement (2026-12-08)
- **Hardware verified:** Intel Core i5-10300H (4C/8T), 16 GB DDR4-2666 dual-channel, 512 GB Gen 3 NVMe SSD, NVIDIA GeForce GTX 1650 4 GB GDDR6 (50W, driver `621.47`).
- **NVENC:** Verified `h264_nvenc` in FFmpeg 9.0.2; added `has_nvenc()` and `video_encode_args()` to `clipper/clipper.py` with `"encoder": "auto"`, `"nvenc_preset": "p4"`, and `"threads": 6` in `clipper/config.json`.
- **Tests:** `python test_clipper.py` passed (`ALL CHECKS PASSED`), including `h264_nvenc` render check.
- **Docs & RECALL MCP:** Updated `GEMINI.md`, `clipper/README.md`, `docs/00-05`, and `.recall/MEMORY.md`; saved project and hardware/architecture memories to `recall` MCP (`project_id: 4b12420a-b618-4737-af78-5ac8042f973b`).

### VOD Pipeline Run — Source 1 (`33JucC6dcRg`) (2026-12-08)
- Registered `source 1` (`@BBKiVines On Bollywood, Money, SRK, Johnny Sins & Relationships | Bhuvan Bam | FO 70 - Raj Shamani`).
- Normalized `subs.hi-orig.json3` into `work/src1/transcript.json` (4082 caption lines).
- Generated `prompt1.txt`..`prompt4.txt`, loaded 6 picks (`clip 1`..`clip 6`) via `--load`, and rendered `clip1.mp4`..`clip6.mp4` with `h264_nvenc`.
- Awaiting human review before `approve` / `upload.py`.

### VOD Pipeline Run — Source 2 (`R67URvv7W8k`) (2026-12-08)
- Registered `source 2` (`THE END OF LILYVILLE? 😱| Lilyville Day 98`).
- Normalized `subs.hi-orig.json3` into `work/src2/transcript.json` (4209 caption lines).
- Generated `prompt1.txt`..`prompt5.txt`, loaded 6 picks (`clip 7`..`clip 12`) via `--load`, and rendered `clip7.mp4`..`clip12.mp4` with `h264_nvenc`.
- Awaiting human review before `approve` / `upload.py`.

### Engine Upgrade: Content-Aware Framing & Podcast/Gaming Modes (2026-12-08)
- Diagnosed static `crop=720:1280:(iw-720)*0.5` root cause across `src1` (two-person podcast cutting both faces) and `src2` (offset talking head + embedded corner webcam cut off).
- Added `clipper/framing.py` + `clipper/models/face_detection_yunet_2023mar.onnx` (228 KB) while keeping `clipper/clipper.py` stdlib-only.
- Added `standard`, `podcast`, and `gaming` modes to `clipper/config.json` and `clipper.py render --mode/--webcam/--sync-offset`.
- Validated visually on real clips (`clip 7` Standard, `clip 1` Podcast, `clip 11` Gaming) and verified via `test_clipper.py` and `test_modes.py`.

### Machine Re-Baseline & Source 2 Run (`bU4K2cLI-IQ`) (2026-12-08)
- Re-verified actual machine: Intel Core i3-9100F (4C/4T), 8 GB RAM, GeForce GT 710 2 GB (`has_nvenc() == False`). Restored `threads: 4`, added `fetch` tuning, `framing.analysis_width: 480`, and greedy `whisper_beam: 1`; docs corrected from the older i5-10300H/GTX 1650 baseline.
- `subs 2` succeeded on retry (HTTP 429 cleared): `subs.en.json3` -> 3019 caption lines in `work/src2/transcript.json`. Whisper was not needed; its 60 s `hi`/`en` test decodes both sounded poor for Hinglish.
- Generated `prompt1.txt`..`prompt3.txt`, saved `picks1.json` (1 pick), `picks2.json` (7 picks), `picks3.json` (0), and loaded 8 clips.
- `render` completed all 8 in ~8 minutes: 720x1280 H.264/AAC, 29.7-54.0 s, burned-in captions/hooks. Framing used dynamic YuNet face tracking (`faces_tracked` 1-2, no static fallback); `blackdetect` found no black segments.
- Outputs: `work/src2/clip1.mp4`..`clip8.mp4`. Awaiting human review; no `approve` / `upload.py` run.
