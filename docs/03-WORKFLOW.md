# 03 -- End-to-End Operational Workflows

## Workflow A: Posted Video (VOD) -- Agentic Mode (Recommended)
Use this workflow to leverage Antigravity IDE/CLI + Gemini Pro without extra API billing or heavy local models.

```powershell
cd clipper

# 1. Register the video URL (fetches/refreshes metadata only; prints source ID, e.g., 1)
python clipper.py add "https://www.youtube.com/watch?v=VIDEO_ID"

# 2. Download & normalize captions into work/src1/transcript.json
#    If YouTube returns HTTP 429 for captions, use whisper.cpp instead:
python clipper.py subs 1
# python clipper.py transcribe 1

# 3. Generate prompt files (work/src1/prompt1.txt, prompt2.txt, ...)
python clipper.py pick 1
```
**4. Antigravity Agent Picking Step:**
- Ask Antigravity IDE/CLI: *"Read `clipper/AGENTS.md`, `clipper/style.md`, and `clipper/work/src1/prompt1.txt`. Save valid picks to `clipper/work/src1/picks1.json` and load them."*
- Antigravity runs:
  ```powershell
  python clipper.py pick 1 --load work\src1\picks1.json
  ```
**5. Render, Review, and Publish:**
```powershell
# 5. Fetch exact clip ranges and render 720x1280 MP4s sequentially
python clipper.py render

# 6. Inspect queue and watch rendered files in work/src1/clip<id>.mp4
python clipper.py status

# 7. Human approval (schedules private video to publish at 18:00 IST / 12:30 UTC)
python clipper.py approve 1 --at 2026-12-10T12:30:00Z
python clipper.py reject 2

# 8. Upload approved clips to YouTube
python upload.py
```

---

## Workflow B: Posted Video (VOD) -- Direct Gemini API Mode
If `GEMINI_API_KEY` is configured in PowerShell, steps 3-4 collapse into one command:
```powershell
python clipper.py add "https://www.youtube.com/watch?v=VIDEO_ID"
python clipper.py subs 1
python clipper.py pick 1 --api
python clipper.py render
python clipper.py status
```

---

## Workflow C: Live Stream Capture & Clipping (Two-Terminal Flow)
Because live streams run continuously, recording (`-c copy`, near-zero CPU) is decoupled from segment processing.

### Terminal A -- Continuous Stream Recorder
```powershell
cd clipper
python clipper.py add "https://www.youtube.com/watch?v=LIVE_STREAM_ID"
python clipper.py record 1
```
- Writes rolling 10-minute transport stream files (`run1_0000.ts`, `run1_0001.ts`, ...) and `segments1.csv` inside `work\src1\live\`.
- Automatically stops if free disk space drops below `min_free_gb` (`10 GB`). Press `Ctrl+C` to stop cleanly.

### Terminal B -- Process Completed Segments
Once `segments1.csv` lists a completed `.ts` segment (do not register the currently active segment still being written):
```powershell
cd clipper

# 1. Register finished segment as its own VOD-like source (prints new source ID, e.g., 2)
python clipper.py add-file work\src1\live\run1_0000.ts

# 2. Transcribe locally via whisper.cpp (requires whisper_exe & whisper_model in config.json)
python clipper.py transcribe 2

# 3. Pick highlights (agentic or --api) and render
python clipper.py pick 2
# (Agent creates picks1.json -> python clipper.py pick 2 --load work\src2\picks1.json)
python clipper.py render
```

---

## Workflow D: Manual Timeline Polish in OpenShot
When an automated crop cuts off an important visual or you want custom overlays/transitions:
1. Open **OpenShot** on Windows.
2. Import either:
   - `work\src<id>\clip<clip_id>.mp4` (to add stickers, zoom keyframes, or B-roll over existing captions), **or**
   - `work\src<id>\raw<clip_id>.mp4` (if you want to re-time cuts or replace burned-in captions).
3. Export from OpenShot at **`720x1280` (9:16), 30 fps, H.264 MP4, AAC audio**.
4. Register the new export in `clips.db` (recomputes `sha256` and resets status to `rendered`):
   ```powershell
   python clipper.py replace <clip_id> "C:\path\to\openshot_export.mp4"
   python clipper.py approve <clip_id> --at 2026-12-10T12:30:00Z
   python upload.py
   ```