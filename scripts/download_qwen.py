"""Download the text model once. Never load a partial or corrupt file."""
import hashlib
from pathlib import Path
from shutil import copyfileobj
from urllib.request import urlopen

URL = "https://huggingface.co/unsloth/Qwen3.5-2B-GGUF/resolve/main/Qwen3.5-2B-Q4_K_M.gguf"
SHA256 = "aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223"


def valid(path: Path) -> bool:
    if not path.is_file():
        return False
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest() == SHA256


if __name__ == "__main__":
    model = Path("/models/qwen.gguf")
    if not valid(model):
        temp = model.with_suffix(".part")
        with urlopen(URL, timeout=120) as response, temp.open("wb") as file:
            copyfileobj(response, file)
        if not valid(temp):
            raise SystemExit("Qwen checksum mismatch")
        temp.replace(model)

