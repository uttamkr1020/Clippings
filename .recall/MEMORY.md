# RECALL Persistent Memory

## Hardware & Runtime Baseline
- **OS:** Windows 10/11 (native execution; no Docker Desktop or WSL2 containers).
- **CPU:** Intel Core i3-9100F @ 3.60 GHz (4C/4T, no Quick Sync).
- **RAM:** 8 GB DDR4 (single-heavy-job execution, `heavy.lock`, `BELOW_NORMAL_PRIORITY_CLASS`, `threads: 4`).
- **Storage:** 512 GB SSD (`min_free_gb: 10`).
- **GPU:** NVIDIA GeForce GT 710 2 GB (no usable NVENC; `encoder: "auto"` falls back to `libx264`).

## Operational Rules
- State lives in `clipper/clips.db` (SQLite WAL). Change it only via `clipper.py` / `upload.py`.
- Human approval gate: never run `approve` or `upload.py` autonomously.
- Default framing: `frame_mode: "crop"`, `crop_x: 0.5`, `720x1280` (`9:16`), `-14 LUFS`.
- YouTube scheduling: `approve <id> --at <UTC>` (e.g. `12:30:00Z` = `18:00 IST`).
- Secret protection: never read, print, log, or commit `client_secret.json`, `token.json`, `cookies.txt`, or `GEMINI_API_KEY`.
