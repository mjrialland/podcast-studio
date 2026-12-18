# Local AI Podcast Production Studio

A private, fully local AI-powered multi-host podcast production studio running on `jon` (Fedora 44, AMD Ryzen AI Max+ 395 / Radeon 8060S).

## Deployment Summary

- **Web UI & API URL**: `http://192.168.68.120:8686` (LAN) / `http://100.78.59.122:8686` (Tailscale) / `http://127.0.0.1:8686` (local)
- **Systemd User Service**: `~/.config/systemd/user/podcast-studio.service` (auto-starts on boot via `loginctl` linger)
- **Application Directory**: `/home/mrialland/podcast-studio`
- **Persistent Data Directory**: `/var/ai/podcast-studio` (SQLite DB, documents, host auditions, voice casting WAVs, episodes, logs, backups)
- **Scratch Directory**: `/scratch/podcast-studio`
- **Default Login**: username `studio`, password configured via `PODCAST_AUTH_PASSWORD` (default `podcast-local-studio`, changeable in the UI or via `/api/auth/change-password`).

## Architecture & Backends

| Component | Engine / Model | Backend |
| :--- | :--- | :--- |
| **Web & Orchestration** | FastAPI + SQLite (WAL + FTS5) + WebSockets | Host Python 3.14 `.venv` |
| **Scriptwriting LLM** | Selectable local GGUFs (`/var/ai/ggufs/`), shared `:8080`/`:8081`, or custom APIs | On-demand Vulkan `llama.cpp` |
| **TTS Engine** | Orpheus 3B (`orpheus-3b-0.1-ft.Q8_0.gguf`) + `hubertsiuzdak/snac_24khz` | Vulkan `llama.cpp` + Py3.12 ML worker |
| **Audio Analysis** | `faster-whisper` + `torchaudio` `WAV2VEC2` CTC forced alignment + VAD | Py3.12 ML worker (`CPU`) |
| **Music Generation** | ACE-Step 1.5 Turbo (`acestep.cpp` reusing `/var/ai/ggufs/` weights) | Vulkan (`acestep.cpp` container) |
| **Mixing & Mastering** | FFmpeg 7.0.2 `filter_complex` (`loudnorm` `-16 LUFS`, `alimiter`, WAV + MP3) | Local FFmpeg binary |
| **Document Ingestion & OCR** | `pypdf`, `pdfplumber`, `python-docx`, `beautifulsoup4`, `pypdfium2`, `RapidOCR` | Host `.venv` + Py3.12 ML worker |

## Key Features

- **Voice Casting & Custom Host Names**: Audition and save WAV previews for all 8 built-in Orpheus voices (`tara`, `leah`, `jess`, `leo`, `dan`, `mia`, `zac`, `zoe`), then assign any voice to any custom-named host (e.g., host script name `"Alice"` mapped to voice `"leah"`).
- **Selectable Script Models & Style Directions**: Choose any local GGUF or configured endpoint per episode and customize style presets (such as *Executive Technical Brief*, *Comedic Storytellers*, *Friendly Debate*, etc.) or free-form directions.
- **Resumable, Cached Pipeline**: Editing a script line only re-synthesizes that utterance; editing timeline timing or mastering settings only re-runs FFmpeg mixing without regenerating speech or music.
- **Sequential Resource Governance**: Monitors `/proc/meminfo` and `/sys/class/drm/card0/device/mem_info_gtt_used` before starting workers and unloads ephemeral containers between stages.

## Service Management

```bash
systemctl --user status podcast-studio.service
systemctl --user restart podcast-studio.service
journalctl --user -u podcast-studio.service -f
```

## Running Tests

```bash
cd /home/mrialland/podcast-studio
./.venv/bin/pytest -v
```
