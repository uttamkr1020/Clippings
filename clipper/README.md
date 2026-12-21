# Clipper (Windows, i3-9100F, 8 GB RAM, GT 710 2 GB)

## Setup (PowerShell)
    winget install Python.Python.3.12
    winget install yt-dlp.yt-dlp
    winget install DenoLand.Deno       # yt-dlp needs a JS runtime for YouTube
    winget install Gyan.FFmpeg         # check: ffmpeg -filters | findstr " ass "
    python -m pip install numpy opencv-python-headless   # for standard/podcast/gaming framing
    python test_clipper.py             # offline self-test
    $env:GEMINI_API_KEY = "..."        # only for pick --api

Framing degrades to static crop automatically if `framing.py`/OpenCV is unavailable.

## Posted video
    python clipper.py add "URL"          # re-adding refreshes title/duration
    python clipper.py subs 1             # if HTTP 429: python clipper.py transcribe 1
    python clipper.py pick 1 --api       # or without --api: writes prompt files for the agent
    python clipper.py pick 1 --load picks1.json
    python clipper.py render             # fetches only the chosen sections, one at a time
    python clipper.py status
    python clipper.py approve 1 --at 2026-12-10T12:30:00Z    # UTC (18:00 IST)
    python upload.py

## Live stream
    python clipper.py add "LIVE_URL"
    python clipper.py record 1           # window A; Ctrl+C to stop
    # window B, for each finished segment (listed in segments<run>.csv):
    python clipper.py add-file work\src1\live\run1_0000.ts     # prints a new source id
    python clipper.py transcribe 2       # needs whisper.cpp paths in config.json
    python clipper.py pick 2 --api
    python clipper.py render

## Manual edit in OpenShot
Export from OpenShot, then: `python clipper.py replace <clip> edited.mp4`, and approve again.
Edit from raw<id>.mp4 if you want to change burned-in captions.

## Upload stuck in "uploading"
Look in YouTube Studio, then `resolve <clip> --youtube-id ID` or `resolve <clip> --retry`.

## Raw commands
    yt-dlp -J --no-playlist "URL"
    yt-dlp -f "bv*[height<=720]+ba/b[height<=720]" --download-sections "*00:12:00-00:12:50" --force-keyframes-at-cuts "URL"
    ffmpeg -ss 2 -i raw.mp4 -t 45 -vf "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,ass=cap.ass" -af loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000 -c:v libx264 -preset veryfast -crf 21 -threads 3 -pix_fmt yuv420p -c:a aac -movflags +faststart out.mp4

## config.json
content_mode: "standard" (face-aware dynamic 9:16 crop), "podcast" (stacked two-speaker with single-speaker fallback), "gaming" (gameplay + face-aware webcam PiP), or "static" (legacy fixed crop/blur).
Override per render: `python clipper.py render --mode podcast`, or `--mode gaming --webcam cam.mp4 --sync-offset auto`.
frame_mode: "crop" (fastest; set crop_x 0 = left, 0.5 = centre, 1 = right) or "blur" (whole frame; fast with NVENC) when using static fallback.
encoder: "auto" (probes h264_nvenc, falls back to libx264 on GT 710), "h264_nvenc", or "libx264".
threads: 4 (matches the 4C/4T i3-9100F; also used by whisper.cpp).
fetch: concurrent_fragments 4 + retries 5 for YouTube; prefer_avc picks H.264 sections; preset/crf 16 control the fast intermediate cut encode.
framing.sample_fps 2.0 and framing.analysis_width 480 keep YuNet face detection cheap on 4 CPU cores.
whisper_beam 1 uses greedy whisper.cpp decoding (much faster on 4 cores); 0 restores the default beam search.
`transcribe <id>` works for URL sources too: it downloads audio once (or reuses `work/src<id>/audio.wav`) before running whisper.cpp.

## Known limits
- Live segments are cut independently: a moment spanning two segments is missed.
- Overlap dedupe is per source. A re-upload of the same video elsewhere counts as new.
- No chat-spike detection or face tracking.
