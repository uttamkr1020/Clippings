# Architectural & Operational Decisions

## 2026-12-03 — Baseline Hardware & Toolchain Decisions
- **CPU encoding over GT 710 NVENC:** GT 710 (Kepler) lacks modern NVENC H.264 quality/support; use `libx264 -preset veryfast -crf 21 -threads 3` at `BELOW_NORMAL_PRIORITY_CLASS`.
- **Single-file stdlib `clipper.py`:** Zero third-party pip dependencies for core clipping/rendering to keep footprint low on 8 GB RAM.
- **SQLite WAL + `heavy.lock`:** Prevents concurrent FFmpeg/Whisper runs and ensures atomic clip state transitions.
- **`crop` default over `blur`:** `crop` is fastest on i3-9100F; `blur` downscales background to quarter resolution (`W//4:H//4`) before `boxblur=6` when full-frame preservation is needed.

## 2026-12-08 — Audit & Hardening Fixes
- **`yt_dlp_cmd` cookie resolution:** Resolve `cookies_file` relative to `clipper/` root and pass `--cookies` only when the file exists.
- **`subs_cmd` `sub_lang: "auto"` handling:** Omit `--sub-langs` when `sub_lang` is `"auto"` so `yt-dlp` uses its default subtitle selection instead of searching for a literal `"auto"` language code.
- **Input & prompt hardening:** Pass `--` before URLs in `yt-dlp` calls, strip `\r` in ASS text, neutralize `</transcript` inside `<transcript>` prompt blocks, validate `--at` ISO-8601 UTC timestamps on `approve`, and guard `upload.py` against missing output files.

## 2026-12-08 — Content-Aware Framing & Multi-Mode Architecture (`framing.py`)
- **Stdlib isolation preserved:** `clipper/clipper.py` remains strictly stdlib-only and delegates composition planning to `clipper/framing.py` via subprocess.
- **Zero new heavyweight packages:** `framing.py` uses already-installed `opencv-python` (`5.0.0`, `cv2.FaceDetectorYN` with 228 KB YuNet ONNX model) + `numpy` (`2.4.6`).
- **Shared tracking + three strategies:** `standard` (dynamic face-aware crop), `podcast` (stacked 2-speaker with spatial track merging, split-seam clamping, and single-speaker fallback), and `gaming` (gameplay + face-aware PiP for embedded or separate webcams with audio-envelope sync estimation).

## 2026-12-08 — Machine Re-Baseline, Fetch & Framing Optimization
- **Actual hardware re-verified:** Intel Core i3-9100F (4C/4T), 8 GB RAM, 512 GB SSD, NVIDIA GeForce GT 710 2 GB (driver 456.71, `has_nvenc() == False`). Earlier i5-10300H/GTX 1650 entries came from a different machine; docs now match reality.
- **Toolchain:** Python 3.12.0, yt-dlp 2026.11.23, FFmpeg 9.1, Deno 2.9.8, whisper.cpp (`ggml-base.bin`). Installed `numpy 2.5.5` + `opencv-python-headless 5.1.0.95` for `framing.py`.
- **Tuned for 4C/4T + no NVENC:** `threads: 4`; `framing.sample_fps: 2.0`; `framing.analysis_width: 480`; NVENC probe still selects `libx264` automatically.
- **Fetch:** added `fetch.concurrent_fragments: 4`, `retries: 5`, H.264/AVC1 format preference, fast `libx264 -preset ultrafast -crf 16` intermediate cuts, and reuse of existing `raw<id>.mp4` on retry.
- **Robustness:** `add` now upserts/refreshes metadata; `subs` reports HTTP 429 clearly; `transcribe` now supports URL sources (reuses `audio.wav` or downloads bestaudio once); `framing.py` failure degrades to static crop instead of failing the render.
- **Tests:** `test_clipper.py` and `test_modes.py` both pass; fixed an environment-dependent cookie test.
