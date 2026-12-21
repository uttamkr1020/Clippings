# 05 -- Automation & Scheduling Strategy

## 1. Automation Philosophy on i3-9100F + 8 GB RAM + GT 710
With **8 GB RAM, a 512 GB SSD, and no usable NVENC on the GT 710**, rendering is CPU-bound (`libx264 -preset veryfast`), so automation strictly serializes heavy work and uses a fast intermediate cut encode. Automation follows a **Semi-Automated Batch + Scheduled Publish** model behind `heavy.lock`:
- **Automated:** Metadata ingestion, subtitle extraction, chunked prompt generation, sequential `yt-dlp` section fetching, `FFmpeg` rendering, SHA-256 verification, and YouTube scheduled release (`publishAt`).
- **Human-Gated:** Final clip approval (`approve`) and OpenShot overrides (`replace`), ensuring zero copyright strikes, broken crops, or low-quality shorts ever publish automatically.

## 2. Included PowerShell Automation Helpers (`scripts/`)
1. **`scripts/bootstrap_windows.ps1`**: Installs missing `winget` tools (`Python 3.12`, `yt-dlp`, `Deno`, `FFmpeg`), verifies `libass` and `libx264` support, installs YouTube upload Python dependencies, and runs `test_clipper.py`.
2. **`scripts/run_vod_pipeline.ps1`**: Automates the front half of a VOD job (`add` -> `subs` -> `pick` via `--api` or prompt generation -> `render` -> `status`) in one sequential, lock-safe command.
3. **`scripts/process_live_segment.ps1`**: Automates processing a completed live `.ts` segment (`add-file` -> `transcribe` -> `pick` -> `render`).

## 3. Optional Windows Task Scheduler Jobs
If you want overnight rendering or batch uploading without keeping terminals open:

### A. Overnight Render Queue (Runs at 02:00 AM daily)
- **Program/script:** `powershell.exe`
- **Arguments:** `-NoProfile -ExecutionPolicy Bypass -Command "cd 'C:\clipper-workflow\clipper'; python clipper.py render"`
- **Safety:** If a render is already running, `heavy.lock` exits immediately without spawning a second FFmpeg process. If free disk space drops below `10 GB`, rendering halts safely.

### B. Approved Upload Worker (Runs every 30 minutes)
- **Program/script:** `powershell.exe`
- **Arguments:** `-NoProfile -ExecutionPolicy Bypass -Command "cd 'C:\clipper-workflow\clipper'; python upload.py"`
- **Safety:** Only uploads clips explicitly marked `approved` by you; skips if `status='uploading'` exists (requiring manual `resolve`) or if `sha256` changed on disk.

## 4. YouTube Scheduling Cadence
Instead of uploading clips one by one throughout the day, approve a batch of clips with staggered UTC timestamps (`--at`):
```powershell
python clipper.py approve 1 --at 2026-12-10T12:30:00Z   # 18:00 IST
python clipper.py approve 2 --at 2026-12-10T15:30:00Z   # 21:00 IST
python clipper.py approve 3 --at 2026-12-11T12:30:00Z   # Next day 18:00 IST
python upload.py
```
YouTube holds all three privately and transitions each to public at its exact `publishAt` timestamp.