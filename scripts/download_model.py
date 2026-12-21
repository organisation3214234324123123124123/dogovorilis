"""Download the local text model once. Never load a partial or corrupt file.

LFM2-1.2B Q8_0 won the comparison with Qwen3.5-2B and OpenReasoning-Nemotron-1.5B on Russian
meeting speech (docs/voice.md): it finds more tasks and is the fastest on CPU.
"""

import hashlib
from pathlib import Path
from shutil import copyfileobj
from urllib.request import urlopen

URL = "https://huggingface.co/LiquidAI/LFM2-1.2B-GGUF/resolve/main/LFM2-1.2B-Q8_0.gguf"
SHA256 = "0d9ec100a0f33048168d1d5b9fb6403f4836adcbbe9c3f2ab7794c96ffee3c3b"
MODEL = Path("/models/lfm2.gguf")


def valid(path: Path) -> bool:
    if not path.is_file():
        return False
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest() == SHA256


if __name__ == "__main__":
    if not valid(MODEL):
        temp = MODEL.with_suffix(".part")
        with urlopen(URL, timeout=120) as response, temp.open("wb") as file:
            copyfileobj(response, file, 1 << 20)
        if not valid(temp):
            raise SystemExit("Model checksum mismatch")
        temp.replace(MODEL)
    # прежняя модель в томе больше не нужна
    for old in MODEL.parent.glob("*.gguf"):
        if old != MODEL:
            old.unlink()
