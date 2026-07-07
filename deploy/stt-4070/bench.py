import argparse
import statistics
import time
from pathlib import Path


MODELS = ["tiny", "base", "small", "medium", "large-v3"]
DEFAULT_CLIP = Path(__file__).resolve().parent / "jfk.wav"


def _detect_device() -> str:
    # ctranslate2 ships with faster-whisper and reports CUDA devices without
    # torch — this venv deliberately has no torch, so probe ctranslate2 first.
    try:
        import ctranslate2

        if ctranslate2.get_cuda_device_count() > 0:
            return "cuda"
    except Exception:
        pass
    try:
        import torch

        if torch.cuda.is_available():
            return "cuda"
    except Exception:
        pass
    return "cpu"


def _load_model(model_size: str, device: str, compute_type: str):
    from faster_whisper import WhisperModel

    try:
        return WhisperModel(
            model_size,
            device=device,
            compute_type=compute_type,
            local_files_only=True,
        )
    except Exception:
        return WhisperModel(model_size, device=device, compute_type=compute_type)


def _run_once(model, clip: Path):
    started = time.monotonic()
    segments, _info = model.transcribe(str(clip))
    text = " ".join(segment.text.strip() for segment in segments)
    infer_ms = (time.monotonic() - started) * 1000
    return infer_ms, text


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark faster-whisper model latency for the S.N.T.N.L 4070 STT server.")
    parser.add_argument("--clip", default=str(DEFAULT_CLIP), help="Audio clip to transcribe 3 times per model.")
    args = parser.parse_args()

    clip = Path(args.clip).expanduser()
    if not clip.exists():
        raise SystemExit(f"clip not found: {clip}")

    device = _detect_device()
    compute_type = "float16" if device == "cuda" else "int8"

    print(f"device={device} compute_type={compute_type} clip={clip}")
    print("model | load_s | p50_infer_ms | text_head(40ch)")
    print("--- | ---: | ---: | ---")
    for model_size in MODELS:
        load_started = time.monotonic()
        model = _load_model(model_size, device, compute_type)
        load_s = time.monotonic() - load_started

        runs = []
        last_text = ""
        for _ in range(3):
            infer_ms, last_text = _run_once(model, clip)
            runs.append(infer_ms)
        text_head = last_text.replace("\n", " ")[:40]
        print(f"{model_size} | {load_s:.2f} | {statistics.median(runs):.1f} | {text_head}")

    print()
    print("Adoption rule: use the largest model with p50 inference < 500 ms on a ~4 s clip.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
