# Antigravity Workspace Instructions -- Clipper Pipeline

You are operating in a **Windows laptop workspace** (**Intel Core i3-9100F @ 3.60 GHz 4C/4T, 8 GB DDR4 RAM, 512 GB SSD, NVIDIA GeForce GT 710 2 GB**). NVENC is unavailable on the GT 710, so `encoder: "auto"` correctly falls back to `libx264`.

## Mandatory Operating Rules
1. **Read Project Rules First:** Always obey `clipper/AGENTS.md` and check `.recall/MEMORY.md` + `clipper/style.md` before planning or picking clips.
2. **Hardware & Memory Discipline:**
   - Never suggest or introduce Docker Desktop, WSL2 containers, local LLMs, or parallel FFmpeg/Whisper processes.
   - Run **one heavy CLI command at a time** (`render`, `transcribe`, `record`).
   - Keep `clipper/clipper.py` strictly Python standard-library only.
3. **Human Approval Gate (Strict):**
   - **NEVER** run `python clipper.py approve ...` or `python upload.py` yourself.
   - Stop after `python clipper.py status`, present the rendered clip paths (`work/src<id>/clip<id>.mp4`), titles, and hooks, and wait for human review.
4. **Secret Protection:**
   - **NEVER** read, print, log, or commit `client_secret.json`, `token.json`, or `GEMINI_API_KEY`.
5. **RECALL Persistent Memory Protocol:**
   - At session start: read `.recall/MEMORY.md`, `.recall/REJECTED_PATTERNS.md`, and the latest entry in `.recall/SESSION_LOG.md`.
   - When clips are rejected or lessons are learned: update `.recall/REJECTED_PATTERNS.md` and distill actionable rules into `clipper/style.md`.
   - At session end: append a concise checkpoint to `.recall/SESSION_LOG.md`.