# PeriodClips

Local, Spanish-first desk that records YouTube/Twitch streams, finds moments in them, renders full-screen 9:16 clips with captions and cover thumbnails, and can send them to social accounts you connect. Runs on Windows at http://127.0.0.1:8765.

## Install (Windows 10/11)

1. On GitHub: **Code > Download ZIP** and unzip it, or `git clone https://github.com/Nesmill/periodclips`.
2. Double-click `INSTALAR.bat`. It sets up Python, the packages and FFmpeg (through winget) and puts a shortcut on the desktop.
3. PeriodClips opens at http://127.0.0.1:8765. The speech model (about 150 MB) downloads on first use.

Optional: AI generation needs the Higgsfield CLI (`npm i -g @higgsfield/cli`, then `higgsfield auth login`) and your own credits. Social sending needs your own Zernio key, entered in the app.

## Producciones: make videos with your agent

A visual desk for short films, anime, ads, history and explainers. A production moves through six stages: idea, script, world (characters and places), storyboard, shots, cut. You can do it by hand, or let an agent harness do the work while you watch.

Connect the harness once, with PeriodClips open:

```
claude mcp add --transport http periodclips http://127.0.0.1:8765/mcp
codex mcp add periodclips --url http://127.0.0.1:8765/mcp
hermes mcp add periodclips --url http://127.0.0.1:8765/mcp
```

Any other MCP client works with the same URL. Then open a production, press **Conectar agente** and paste the message it gives you.

- **You see each step.** What the agent is doing now, every scene, image and take, and a timeline of the whole video.
- **You choose where it stops.** A stage with a stop must be approved before the agent can work on the next one. You can approve, ask for changes on one item, edit it yourself, or pause everything.
- **Credits are yours.** Each paid render waits for your approval with its price, unless you give the production a credit budget.
- **Bring your own media.** The agent can attach files made with any tool, so Higgsfield is not required.
- **Watch it early.** The local cut works at any point: shots without video use their frame, and shots without a frame use a text card.

The MCP server only answers on this computer. It lets a connected agent read image, video and audio files you can read, in order to attach them.

All your data (database, keys, recordings, clips, settings) stays in `data/` (or `CLIP_DATA`), which is never committed.

### Personal settings (`data/settings.json`)

```json
{
  "brand": "PeriodClips · @yourhandle",
  "cover_tag": "YOUR BRAND",
  "hashtags": {"game": "#gaming #streamer", "other": "", "rules": [{"match": "gta", "tags": "#GTA6"}]},
  "autopilot": {"enabled": false, "window_minutes": 60,
                "routes": {"game": [{"provider": "zernio", "account_id": "<id>", "label": "Instagram · @you"}], "other": []}}
}
```

The automatic hourly publisher (`autopilot`) is off and has no destinations until you set them. Only clip and publish footage you have the rights to use.

## Operation

- One current recording session; no recording-history list or manual cut controls.
- One FFmpeg process writes ~60-second source chunks and a short rolling HLS preview from the same video/audio inputs. The panel shows that feed live with an EN VIVO tag; **Ampliar** opens it full screen (Cerrar or Esc returns it), and a "Ver en vivo" button appears if the browser blocks autoplay. Playback is delayed and pausing/muting the preview does not stop server capture. Use Detener grabación to stop.
- Each exported clip is reframed per shot with a local face detector (OpenCV YuNet, models/face_detection_yunet_2023mar.onnx): close crop on whoever is talking (mouth-motion proxy, minus global camera motion), a two-shot only when both faces physically fit a 9:16 frame, and the whole stage with a blurred background fill when nobody is clearly talking or the group is spread out. Shots hold at least 2 s and near-identical crops are coalesced so the framing does not flicker.
- Clips can be deleted from the dashboard (two-step confirm) — the MP4, ASS subtitle file, JSON sidecar and database row are removed. Deletion is permanent.
- Local faster-whisper base (CPU int8) transcribes finalized chunks. Each candidate window includes the prior adjacent chunk from the same connection attempt. Cuts can span that boundary.
- The local selector looks for related setups and payoffs in English and Spanish: narrated gameplay, counterintuitive advice, practical lists, answered questions, reveals, counterpoints, story twists and explicit punchlines. It can return no clips. An audio spike alone is not enough, and purely visual gameplay, sarcasm and implicit payoffs are not reliably detected. The JSON `viral_score` is an editorial heuristic, not a performance forecast. See `EDITORIAL-IDEAS.md` for what to build and measure next.
- Accepted proposals keep their chronological order and put up to five words from the opening on-screen for 2.5 seconds. The JSON sidecar stores the selection, cuts and any suggested teaser; the teaser is not automatically spliced into the video. `verify_editorial_render.py` checks the opening and each side of a cut against clocked synthetic footage.
- **Several streams at once:** up to 3 captures run in parallel, each with its own preview, analysis, review leads and recovery. While recording, paste another link and press **＋ Grabar también este directo**; tabs above the monitor switch the preview and controls. **Reemplazar esta captura** replaces only the selected stream. The same source cannot be recorded twice. ASR runs one minute at a time across all streams, so a busy machine may analyze with some delay.
- **Lotes para revisión con IA:** with «Guardar 60 min completos» checked (or **Guardar 60 min para revisión con IA** on a running stream), every analyzed minute is kept in `data/batches/<id>/` (hard link, no extra disk while the live copy exists) instead of being removed by the rolling cleanup. Each batch writes `manifest.json`, `TRANSCRIPT.md` (timestamped transcript plus marks, ratings, automatic clips and reconnect gaps) and `AI-REVIEW.md` (review instructions). Ask the assistant «Revisa el lote <id>»: it reads the documents, checks the footage, and finishes chosen moments with `POST /api/batch/<id>/draft {start,end,title}` (batch seconds), which renders a 9:16 captioned draft into **Revisión**. Optional `cuts` (several ranges to drop dead air), `framing` (per range `"wide"` or a 0–1 horizontal position for a full-height 9:16 crop) and `captions` (corrected lines in final-clip seconds, replacing ASR) let the reviewer finish the edit. `verify_batch_draft.py <spec.json> <batch id>` measures audio and picture lag of a draft against the batch source at two points per range. Drafts cannot cross a reconnect gap. Batches close at the target, when the capture stops, or below 10 GB free disk; delete them from the panel when done. Mark times in a batch are approximate (about 1–2 s).
- **Pistas y marcas** is a separate review queue. Visual scouting flags sustained image changes near audio peaks; it does not identify the event or promote it to a clip. **Marcar momento** saves up to 8 seconds before and 10 after the player's selected frame, subject to available buffered footage. Preview, jump to the marked point, download the review fragment, or discard it from that queue. Open **Editar y crear clip vertical**, pick in/out from playback (or enter seconds), and optionally add a short opening title. **Crear clip 9:16** makes a separate 720×1280 MP4 with the original audio, locally generated captions when speech is recognized, and full-frame composition. The original fragment is not modified; the export appears under **Revisión**, not on any social platform.
- Automatic editorial clips use a 12–58 s final duration and may trim gaps longer than 5 s between transcript lines. The video and audio use the same source ranges; the existing legacy exporter still uses its original short-form and silence settings.
- The speaker shot pushes in gradually (about 14% over the shot, 6% on a two-shot) via a per-frame `scale`; wide group shots stay still. `zoompan` was tried first and under-delivered the requested factor.
- Each selected moment is classified into a **beat** — `pelea`, `risa`, `revelacion`, `pregunta`, `calma` — from transcript cues plus audio energy/peak/spectral flux (`beats.py`). The beat labels the clip and feeds the review preference score; it does not override the editorial selection gate.
- The system learns from review (`prefs.py`, `data/preferences.json`): **Guardar** on a clip counts as acceptance, **Eliminar** as rejection. Counts per beat, framing and kept length produce a bias multiplier (0.65–1.35, neutral until 3 signals) that adjusts the export gate and the target length. This is learning from the editor's own choices — it is not platform performance data.
- Automatic exports use the speaker-aware crop above; source cleanup only happens after an export passes audio/video and duration probes.
- Cleanup retains the two newest successfully processed chunks. A pending/error chunk blocks cleanup; rendering/ASR errors never mean 'no clip'. A Retry analysis button requeues errors.
- Source acquisition retries with fresh URLs; capture stalls trigger recovery. Five consecutive short/failed attempts end the session with an error. Per-session archive backlog above 2 GiB or disk free below 3 GiB stops capture instead of deleting unprocessed sources. These are safety limits, not a full quota manager.
- Streams with a streamer facecam (game + webcam in a corner) get an `overlay` edit instead of a giant face: long shots are cut every ~6 s into a stacked band (gameplay on top, webcam framed naturally below, cam sliding in) alternating with full-frame 16:9 gameplay over a blurred fill. Detection is one small, edge-hugging face that is at least 1.2× smaller than any other face, so game characters are not mistaken for the cam.
- Audio is re-encoded and shifted to match the picture: the two HLS renditions describe the same broadcast with different timelines (video PTS 7760 vs audio 8222 at the same media sequence), and FFmpeg drops each input's start time, which made the voice lead by that gap. `autoclips.av_offset` probes both playlists and the difference is baked in with `adelay`/`atrim` (`-itsoffset` has no effect after rebasing). The dashboard shows "Sincronizando audio con el video · +2.0 s" when it applies.
- La fuente se puede cambiar en caliente: el campo sigue editable mientras graba, el sondeo no pisa lo que escribes, y **Cambiar a este enlace** detiene la captura y arranca la nueva en una sola llamada (`/api/switch`). El último enlace se guarda en `data/settings.json` y se restaura al reabrir.
- Restart hygiene: every start kills orphan FFmpeg writers that still point at `data/live` (`kill_orphan_captures`), stopping a session kills the FFmpeg process tree, and a second instance refuses to start when the port is taken. Without this, several captures wrote the same `live.m3u8` and the live view jumped between old positions with a bogus duration.
- The live preview is a short sliding window (2 s segments, 12 entries) and the player re-seeks to the live edge when it falls >12 s behind, with an "Ir al vivo" button; a preview-file janitor deletes only segments the playlist no longer lists and that are older than 2 minutes (deleting a listed segment kills FFmpeg).
- Clips are retained in data/auto_clips; temporary archives and live preview files are under data/live. v2 metadata is data/auto.sqlite3. Pre-v2 recordings and database are preserved, NOT bulk-deleted or migrated.
- Raw cleanup is irreversible. Transcript scoring is a first-pass MVP that needs calibration against human-labeled clips before unattended high-stakes use. There is no proven 24/7 SLA.

## Environment

Python 3.12 isolated .venv. Restore via uv venv --python C:/Python312/python.exe .venv and uv pip install --python .venv/Scripts/python.exe -r requirements.lock.txt.

Model files reside under models/base. Production loads them local_files_only=True. Initial download: .venv/Scripts/python.exe -c "from faster_whisper import WhisperModel; WhisperModel('base', device='cpu', compute_type='int8', download_root='models/base')".

PyAV is pinned to 16.1.0 because 19.0.2 rejected faster-whisper 1.2.1's metadata_errors argument during an actual transcription test. ffmpeg/ffprobe and yt-dlp are discovered on PATH. Hls.js 1.7.4 is vendored in static/. No external frontend script is needed at runtime.

## Verification

- .venv/Scripts/python.exe -m unittest test_auto test_pipeline -v
- .venv/Scripts/python.exe integration_check.py (reads an existing test recording, isolated outputs)
- Legacy regression: python -m unittest test_live_formats -v; python test_studio.py

Verified on a real public stream: archive capture, local transcription, actual automatic candidate/export, advancing playback from the same capture, cleanup, and automatic recovery after forcibly interrupting the FFmpeg child. A cross-minute render was separately verified with an explicitly labeled fixture; it is not presented as a detector-quality benchmark. Browser checks covered desktop and 390px mobile layouts with no horizontal overflow.

Bring the browser test tab to the foreground before diagnosing media startup: hidden Chromium tabs suspended MediaSource opening in this environment. A readyState of zero in a hidden tab was not a stream failure.

## Deployment limits

Loopback-only; reject foreign-origin writes; public media routes expose only preview fragments and exported clips, not databases or minute archives. This is not internet-ready: add authentication, reverse-proxy/TLS/access controls, global disk quotas, monitoring, and longer interruption/soak tests before a VPS move. Social publishing, comments, performance feedback, and automatic speaker reframing are not implemented. New exports now include local ASR-based burned subtitles, source attribution and an editorial provenance sidecar; these are accessibility/traceability improvements, not originality or monetization certification. Continuous competitor-trend monitoring remains unconnected.
