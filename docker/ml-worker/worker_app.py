"""Isolated Python 3.12 ML worker: SNAC 24kHz decoder, Whisper/Wav2Vec2 aligner, RapidOCR."""

from __future__ import annotations

import io
import os
import re
import threading
import wave
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
import torch
from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel

app = FastAPI(title="Podcast Studio ML Worker (Py3.12)")

_snac_model = None
_snac_lock = threading.Lock()
_whisper_model = None
_whisper_lock = threading.Lock()
_align_cache: dict[str, tuple[Any, Any]] = {}
_align_lock = threading.Lock()
_ocr_engine = None
_ocr_lock = threading.Lock()


def get_snac():
    global _snac_model
    with _snac_lock:
        if _snac_model is None:
            from snac import SNAC

            _snac_model = SNAC.from_pretrained("hubertsiuzdak/snac_24khz").eval()
        return _snac_model


def get_whisper(model_size: str = "small.en"):
    global _whisper_model
    with _whisper_lock:
        if _whisper_model is None:
            from faster_whisper import WhisperModel

            _whisper_model = WhisperModel(model_size, device="cpu", compute_type="int8", cpu_threads=8)
        return _whisper_model


def get_wav2vec2_aligner(lang: str = "en"):
    with _align_lock:
        if lang not in _align_cache:
            import torchaudio

            bundle = torchaudio.pipelines.WAV2VEC2_ASR_BASE_960H
            model = bundle.get_model().eval()
            labels = bundle.get_labels()
            _align_cache[lang] = (model, labels)
        return _align_cache[lang]


def get_ocr():
    global _ocr_engine
    with _ocr_lock:
        if _ocr_engine is None:
            from rapidocr_onnxruntime import RapidOCR

            _ocr_engine = RapidOCR()
        return _ocr_engine


class SnacDecodeRequest(BaseModel):
    token_ids: list[int]


class AlignRequest(BaseModel):
    audio_path: str
    expected_text: str = ""
    language: str = "en"
    whisper_model: str = "small.en"


class OcrRequest(BaseModel):
    pdf_path: str
    max_pages: int = 100


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "python": "3.12", "torch": torch.__version__}


@app.post("/snac/decode")
def snac_decode(body: SnacDecodeRequest) -> Response:
    ids = body.token_ids
    num_frames = len(ids) // 7
    if num_frames < 1:
        raise HTTPException(status_code=400, detail="Need at least 7 SNAC tokens")

    frame = ids[: num_frames * 7]
    c0, c1, c2 = [], [], []
    for j in range(num_frames):
        i = 7 * j
        c0.append(frame[i])
        c1.extend([frame[i + 1], frame[i + 4]])
        c2.extend([frame[i + 2], frame[i + 3], frame[i + 5], frame[i + 6]])

    codes = [
        torch.tensor(c0, dtype=torch.int32).unsqueeze(0),
        torch.tensor(c1, dtype=torch.int32).unsqueeze(0),
        torch.tensor(c2, dtype=torch.int32).unsqueeze(0),
    ]
    for c in codes:
        if torch.any(c < 0) or torch.any(c >= 4096):
            raise HTTPException(status_code=400, detail="SNAC codebook index out of [0, 4095]")

    snac = get_snac()
    with torch.inference_mode():
        audio_hat = snac.decode(codes)

    pcm = audio_hat.squeeze().detach().cpu().numpy()
    pcm = np.clip(pcm, -1.0, 1.0)
    pcm_i16 = (pcm * 32767.0).astype(np.int16)

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(pcm_i16.tobytes())

    return Response(content=buf.getvalue(), media_type="audio/wav")


@app.post("/align/analyze")
def align_analyze(body: AlignRequest) -> dict[str, Any]:
    """Transcribe, align word-level timestamps with Wav2Vec2 CTC, and compute acoustic metrics."""
    audio_path = Path(body.audio_path)
    if not audio_path.exists():
        raise HTTPException(status_code=404, detail=f"Audio not found: {audio_path}")

    wav_data, sr = sf.read(str(audio_path), dtype="float32")
    if wav_data.ndim > 1:
        wav_data = wav_data.mean(axis=1)
    duration_ms = int((len(wav_data) / sr) * 1000) if sr > 0 else 0

    # Acoustic stats: RMS, peak clipping, speech onset/offset via short-time energy
    peak_amp = float(np.max(np.abs(wav_data))) if len(wav_data) else 0.0
    rms_amp = float(np.sqrt(np.mean(wav_data**2))) if len(wav_data) else 0.0
    clipping_samples = int(np.sum(np.abs(wav_data) >= 0.99)) if len(wav_data) else 0

    win = max(1, int(sr * 0.02))  # 20ms frames
    n_win = len(wav_data) // win
    onset_ms = 0
    offset_ms = duration_ms
    pauses: list[dict[str, int]] = []
    if n_win > 0:
        frames = wav_data[: n_win * win].reshape(n_win, win)
        frame_rms = np.sqrt(np.mean(frames**2, axis=1))
        thresh = max(0.008, rms_amp * 0.15)
        active = frame_rms > thresh
        active_idx = np.where(active)[0]
        if len(active_idx) > 0:
            onset_ms = int(active_idx[0] * 20)
            offset_ms = int((active_idx[-1] + 1) * 20)
            # Detect internal silent gaps >= 220ms
            gap_start = None
            for idx in range(int(active_idx[0]), int(active_idx[-1]) + 1):
                if not active[idx] and gap_start is None:
                    gap_start = idx
                elif active[idx] and gap_start is not None:
                    gap_ms = (idx - gap_start) * 20
                    if gap_ms >= 220:
                        pauses.append({"start_ms": gap_start * 20, "end_ms": idx * 20, "duration_ms": gap_ms})
                    gap_start = None

    # Transcribe via faster-whisper using resampled 16kHz float32 numpy array (bypasses PyAV)
    import torchaudio

    wav_16k = wav_data
    if sr != 16000:
        wav_16k = torchaudio.functional.resample(torch.from_numpy(wav_data).unsqueeze(0), sr, 16000).squeeze(0).numpy()
    whisper = get_whisper(body.whisper_model)
    segments, _ = whisper.transcribe(wav_16k.astype(np.float32), word_timestamps=True, vad_filter=False)
    seg_list = list(segments)
    transcript = " ".join(s.text.strip() for s in seg_list).strip()
    whisper_words: list[dict[str, Any]] = []
    for s in seg_list:
        for w in s.words or []:
            whisper_words.append(
                {
                    "word": w.word.strip(),
                    "start_ms": int(w.start * 1000),
                    "end_ms": int(w.end * 1000),
                    "prob": round(float(w.probability), 3),
                }
            )

    # Phoneme-level Wav2Vec2 CTC forced alignment for millisecond-accurate word bounds
    aligned_words: list[dict[str, Any]] = []
    align_source = "whisper"
    target_text = transcript or body.expected_text
    if target_text and len(wav_data) > sr * 0.15:
        try:
            aligned_words = _ctc_force_align(wav_data, sr, target_text)
            if aligned_words:
                align_source = "wav2vec2_ctc"
        except Exception:
            aligned_words = []

    if not aligned_words:
        aligned_words = whisper_words

    return {
        "duration_ms": duration_ms,
        "sample_rate": sr,
        "onset_ms": onset_ms,
        "offset_ms": offset_ms,
        "peak_amplitude": round(peak_amp, 4),
        "rms_amplitude": round(rms_amp, 4),
        "clipping_detected": clipping_samples > 10,
        "clipping_samples": clipping_samples,
        "pauses": pauses,
        "transcript": transcript,
        "align_source": align_source,
        "words": aligned_words,
    }


def _ctc_force_align(wav_data: np.ndarray, sr: int, text: str) -> list[dict[str, Any]]:
    import torchaudio

    model, labels = get_wav2vec2_aligner("en")
    waveform = torch.from_numpy(wav_data).unsqueeze(0)
    if sr != 16000:
        waveform = torchaudio.functional.resample(waveform, sr, 16000)

    with torch.inference_mode():
        emissions, _ = model(waveform)
        emissions = torch.log_softmax(emissions, dim=-1)[0].cpu()

    dictionary = {c: i for i, c in enumerate(labels)}
    raw_words = [w for w in re.sub(r"[^A-Za-z0-9'\s]", " ", text.upper()).split() if w]
    if not raw_words:
        return []

    tokens: list[int] = []
    word_char_counts: list[int] = []
    for w in raw_words:
        w_tokens = [dictionary[c] for c in w if c in dictionary]
        if w_tokens:
            tokens.extend(w_tokens)
            word_char_counts.append(len(w_tokens))
        else:
            word_char_counts.append(0)

    if not tokens:
        return []

    blank_id = 0
    targets = torch.tensor([tokens], dtype=torch.int32)
    alignments, scores = torchaudio.functional.forced_align(emissions.unsqueeze(0), targets, blank=blank_id)
    aligned = alignments[0]
    token_spans = torchaudio.functional.merge_tokens(aligned, scores[0])

    ratio = (len(wav_data) / sr * 1000.0) / max(1, emissions.shape[0])
    out: list[dict[str, Any]] = []
    cursor = 0
    for w, cnt in zip(raw_words, word_char_counts):
        if cnt == 0:
            continue
        spans = token_spans[cursor : cursor + cnt]
        cursor += cnt
        if not spans:
            continue
        out.append(
            {
                "word": w.lower(),
                "start_ms": int(spans[0].start * ratio),
                "end_ms": int(spans[-1].end * ratio),
                "prob": round(float(np.mean([s.score for s in spans])), 3),
            }
        )
    return out


@app.post("/ocr/pdf")
def ocr_pdf(body: OcrRequest) -> dict[str, Any]:
    import pypdfium2 as pdfium

    pdf_path = Path(body.pdf_path)
    if not pdf_path.exists():
        raise HTTPException(status_code=404, detail=f"PDF not found: {pdf_path}")

    ocr = get_ocr()
    doc = pdfium.PdfDocument(str(pdf_path))
    pages_out: list[dict[str, Any]] = []
    n_pages = min(len(doc), body.max_pages)
    for i in range(n_pages):
        page = doc[i]
        bitmap = page.render(scale=2.0)
        pil_img = bitmap.to_pil()
        res, _ = ocr(np.array(pil_img))
        lines = [item[1] for item in (res or []) if len(item) >= 2]
        pages_out.append({"page_number": i + 1, "text": "\n".join(lines)})
    return {"page_count": len(doc), "ocr_pages": pages_out}
