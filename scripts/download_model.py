"""Download the local text model once. Never load a partial or corrupt file.

LFM2-1.2B Q8_0 won the comparison with Qwen3.5-2B and OpenReasoning-Nemotron-1.5B on Russian
meeting speech (docs/voice.md): it finds more tasks and is the fastest on CPU.
"""

import hashlib
import time
from pathlib import Path
from shutil import copyfileobj
from urllib.request import Request, urlopen

URL = "https://huggingface.co/LiquidAI/LFM2-1.2B-GGUF/resolve/main/LFM2-1.2B-Q8_0.gguf"
SHA256 = "0d9ec100a0f33048168d1d5b9fb6403f4836adcbbe9c3f2ab7794c96ffee3c3b"
SIZE = 1_246_251_968
MODEL = Path("/models/lfm2.gguf")


def valid(path: Path) -> bool:
    if not path.is_file():
        return False
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest() == SHA256


def fetch(temp: Path, attempts: int = 8) -> None:
    """Скачивание с докачкой: соединение с Hugging Face иногда обрывается на середине."""
    for attempt in range(attempts):
        done = temp.stat().st_size if temp.exists() else 0
        if done >= SIZE:
            return
        request = Request(URL, headers={"Range": f"bytes={done}-"} if done else {})
        try:
            with urlopen(request, timeout=120) as response:
                # сервер без поддержки Range отдаёт файл целиком - тогда пишем заново
                mode = "ab" if done and response.status == 206 else "wb"
                with temp.open(mode) as file:
                    copyfileobj(response, file, 1 << 20)
        except OSError as error:
            print(f"Загрузка прервалась ({error}), попытка {attempt + 2} из {attempts}")
            time.sleep(5)


if __name__ == "__main__":
    if not valid(MODEL):
        temp = MODEL.with_suffix(".part")
        fetch(temp)
        if not valid(temp):
            temp.unlink(missing_ok=True)
            raise SystemExit("Model checksum mismatch")
        temp.replace(MODEL)
    # прежняя модель в томе больше не нужна
    for old in MODEL.parent.glob("*.gguf"):
        if old != MODEL:
            old.unlink()
