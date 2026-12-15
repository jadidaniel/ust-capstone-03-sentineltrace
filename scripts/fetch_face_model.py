"""Download the pretrained face-embedding weights once, into FACE_MODEL_DIR (default models/).

Run by hand (needs internet). The service never downloads weights at runtime, and tests never need them.
Usage: python scripts/fetch_face_model.py
"""

import os
import sys
import urllib.request
from pathlib import Path

URL = "https://github.com/timesler/facenet-pytorch/releases/download/v2.2.9/20180402-114759-vggface2.pt"
NAME = "20180402-114759-vggface2.pt"


def main() -> int:
    target_dir = Path(os.getenv("FACE_MODEL_DIR") or "models")
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / NAME
    if target.is_file():
        print(f"already present: {target}")
        return 0
    print(f"downloading {URL}")
    urllib.request.urlretrieve(URL, target)
    print(f"saved {target} ({target.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
