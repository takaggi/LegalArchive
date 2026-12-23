"""Standalone setup utility. Never invoked by LegalArchive itself."""
import hashlib
from pathlib import Path
import tarfile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1] / ".cache" / "models"
BASE = "https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/"
SHA256 = {
    "det": "50446E5D01AC2A73D5319C89513281F6578414C888C602F9AF13F93FEEFFFC58",
    "rec": "566B9512B34E34A9F0DB54D87B51FA5A0B9ED2CF1AB7E49728CC0B8B5A64F414",
}


if __name__ == "__main__":
    ROOT.mkdir(parents=True, exist_ok=True)
    for name, expected in SHA256.items():
        path = ROOT / f"PP-OCRv5_mobile_{name}_infer.tar"
        if not path.exists():
            with urlopen(BASE + path.name, timeout=90) as response:
                data = response.read()
            if hashlib.sha256(data).hexdigest().upper() != expected:
                raise ValueError("Model archive mismatch")
            path.write_bytes(data)
        if hashlib.sha256(path.read_bytes()).hexdigest().upper() != expected:
            raise ValueError("Model archive mismatch")
        with tarfile.open(path) as archive:
            archive.extractall(ROOT, filter="data")
        print(path.name, "OK")
