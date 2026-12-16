"""Local Fluid Speech Pro transcription on the CPU."""

import os
import re
from functools import lru_cache
from pathlib import Path
from threading import Lock
from unicodedata import normalize

import numpy as np

MODEL = "FluidVoice-Labs/fluid-speech-pro-onnx"
REVISION = "fa588e9f87f1b9ad0ca2e2d8f7eaf84dc3803581"
MODEL_DIR = Path(__file__).resolve().parent / ".runtime" / "fluid-speech-pro"
MODEL_FILES = ("config.json", "vocab.txt", "encoder-model.int8.onnx", "encoder-model.int8.onnx.data",
               "decoder_joint-model.int8.onnx", "decoder_joint-model.int8.onnx.data")
RATE = 16000
_inference = Lock()


@lru_cache(maxsize=1)
def _recognizer():
    if not all((MODEL_DIR / name).is_file() for name in MODEL_FILES):
        raise RuntimeError("The speech model is missing. Run python -m speech_asr to install it.")

    import onnx_asr
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = min(4, os.cpu_count() or 1)
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return onnx_asr.load_model(path=MODEL_DIR, quantization="int8",
                               providers=["CPUExecutionProvider"], sess_options=options)


def _windows(samples):
    limit = 15 * RATE
    stride = 1280
    while len(samples) > limit:
        start = 10 * RATE
        end = start + (limit - start) // stride * stride
        frames = samples[start:end].reshape(-1, stride)
        energy = np.mean(np.square(frames), axis=1)
        quiet = int(np.argmin(np.convolve(energy, np.ones(3), mode="valid"))) + 1
        split = start + quiet * stride + stride // 2
        yield samples[:split]
        samples = samples[split:]
    if len(samples):
        yield samples


def warmup():
    with _inference:
        _recognizer()


def transcribe(pcm):
    if not pcm:
        return ""
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
    try:
        with _inference:
            model = _recognizer()
            return " ".join(model.recognize(clip, sample_rate=RATE).strip()
                            for clip in _windows(samples)).strip()
    except Exception as error:
        raise RuntimeError(f"Fluid Speech Pro could not transcribe this audio. {error}") from error


def transcripts_agree(first, second):
    def words(text):
        return re.findall(r"[^\W_]+", normalize("NFKC", text).casefold())

    tokens = words(first)
    return bool(tokens and tokens == words(second))


if __name__ == "__main__":
    from huggingface_hub import snapshot_download

    snapshot_download(MODEL, revision=REVISION, local_dir=MODEL_DIR,
                      allow_patterns=[*MODEL_FILES, "LICENSE", "NOTICE"])
