"""FFmpeg multitrack timeline mixer and loudness mastering engine."""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path
from typing import Any

from podcast_studio.core.config import Settings
from podcast_studio.timeline.schema import ProductionTimeline

logger = logging.getLogger("podcast_studio.audio_prod")


class AudioMixer:
    """Renders a ProductionTimeline into stereo WAV master and MP3 distribution exports via FFmpeg."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def probe_loudness(self, audio_path: Path) -> dict[str, Any]:
        """Measure integrated LUFS & true peak using FFmpeg ebur128 filter."""
        cmd = [
            self.settings.ffmpeg_bin,
            "-nostats",
            "-i",
            str(audio_path),
            "-filter_complex",
            "ebur128=peak=true",
            "-f",
            "null",
            "-",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        integrated = None
        true_peak = None
        for line in proc.stderr.splitlines():
            s = line.strip()
            if s.startswith("I:") and "LUFS" in s:
                try:
                    integrated = float(s.split("I:")[1].split("LUFS")[0].strip())
                except Exception:
                    pass
            elif s.startswith("Peak:") and "dBFS" in s:
                try:
                    true_peak = float(s.split("Peak:")[1].split("dBFS")[0].strip())
                except Exception:
                    pass
        return {"integrated_lufs": integrated, "true_peak_dbfs": true_peak}

    def render_timeline(
        self,
        timeline: ProductionTimeline,
        episode_dir: Path,
        target_lufs: float = -16.0,
        true_peak_db: float = -1.5,
    ) -> dict[str, Any]:
        """Build deterministic FFmpeg filter_complex graph and render WAV + MP3."""
        final_dir = episode_dir / "final"
        final_dir.mkdir(parents=True, exist_ok=True)
        master_wav = final_dir / "episode_master.wav"
        dist_mp3 = final_dir / "episode.mp3"

        media_events = [
            ev
            for ev in timeline.events
            if ev.source_ref and Path(ev.source_ref).exists() and ev.type not in ("MUSIC_DUCK", "MUSIC_RISE", "PAUSE", "SILENCE")
        ]
        if not media_events:
            raise ValueError("Timeline has no renderable audio events")

        duck_windows = [ev for ev in timeline.events if ev.type == "MUSIC_DUCK"]

        inputs: list[str] = []
        filter_parts: list[str] = []
        mix_labels: list[str] = []

        for idx, ev in enumerate(media_events):
            inputs.extend(["-i", str(ev.source_ref)])
            dur_s = max(0.05, (ev.end_ms - ev.start_ms) / 1000.0)
            fade_in_s = max(0.005, ev.fade_in_ms / 1000.0)
            fade_out_s = max(0.01, ev.fade_out_ms / 1000.0)
            fade_out_start = max(0.0, dur_s - fade_out_s)
            delay_ms = max(0, int(ev.start_ms))

            chain = (
                f"[{idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,"
                f"atrim=duration={dur_s:.3f},asetpts=PTS-STARTPTS,"
                f"afade=t=in:st=0:d={fade_in_s:.3f},"
                f"afade=t=out:st={fade_out_start:.3f}:d={fade_out_s:.3f},"
                f"volume={ev.volume_db:.2f}dB"
            )

            # Apply ducking volume envelope for music events overlapping MUSIC_DUCK windows
            if ev.type == "MUSIC" and duck_windows:
                for d_ev in duck_windows:
                    rel_start = max(0.0, (d_ev.start_ms - ev.start_ms) / 1000.0)
                    rel_end = max(rel_start + 0.1, (d_ev.end_ms - ev.start_ms) / 1000.0)
                    duck_rel_db = d_ev.volume_db - ev.volume_db
                    chain += f",volume={duck_rel_db:.2f}dB:enable='between(t,{rel_start:.3f},{rel_end:.3f})'"

            chain += f",adelay={delay_ms}|{delay_ms}[a{idx}]"
            filter_parts.append(chain)
            mix_labels.append(f"[a{idx}]")

        total_s = max(1.0, timeline.total_duration_ms / 1000.0)
        # normalize=0 prevents amix from dividing volume by N tracks; loudnorm + alimiter handle mastering
        mix_cmd = (
            "".join(mix_labels)
            + f"amix=inputs={len(mix_labels)}:duration=longest:dropout_transition=0:normalize=0,"
            + f"atrim=duration={total_s:.3f},"
            + f"loudnorm=I={target_lufs:.1f}:TP={true_peak_db:.1f}:LRA=9,"
            + "alimiter=limit=0.95[out]"
        )
        filter_parts.append(mix_cmd)
        filter_graph = ";".join(filter_parts)

        wav_cmd = [
            self.settings.ffmpeg_bin,
            "-y",
            *inputs,
            "-filter_complex",
            filter_graph,
            "-map",
            "[out]",
            "-c:a",
            "pcm_s16le",
            "-ar",
            "48000",
            "-ac",
            "2",
            str(master_wav),
        ]
        proc_wav = subprocess.run(wav_cmd, capture_output=True, text=True)
        if proc_wav.returncode != 0:
            raise RuntimeError(f"FFmpeg WAV render failed: {proc_wav.stderr[-1200:]}")

        mp3_cmd = [
            self.settings.ffmpeg_bin,
            "-y",
            "-i",
            str(master_wav),
            "-c:a",
            "libmp3lame",
            "-b:a",
            "192k",
            str(dist_mp3),
        ]
        proc_mp3 = subprocess.run(mp3_cmd, capture_output=True, text=True)
        if proc_mp3.returncode != 0:
            raise RuntimeError(f"FFmpeg MP3 export failed: {proc_mp3.stderr[-800:]}")

        loudness = self.probe_loudness(master_wav)
        render_log = {
            "master_wav": str(master_wav),
            "dist_mp3": str(dist_mp3),
            "target_lufs": target_lufs,
            "true_peak_db": true_peak_db,
            "measured": loudness,
            "ffmpeg_wav_cmd": wav_cmd,
            "ffmpeg_mp3_cmd": mp3_cmd,
        }
        (final_dir / "render_log.json").write_text(json.dumps(render_log, indent=2), encoding="utf-8")
        return render_log
