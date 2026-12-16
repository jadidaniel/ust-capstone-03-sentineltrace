"""Download the gated Llama Prompt Guard 2 (22M) weights once, into PROMPT_GUARD_DIR.

Run by hand (needs internet). The service never downloads weights at runtime, and tests never need them.
Before running: accept Meta's licence on https://huggingface.co/meta-llama/Llama-Prompt-Guard-2-22M with your
Hugging Face account, create a read token, and export it as HF_TOKEN. The token is read from the environment
only; it is never printed or stored.

Usage: HF_TOKEN=... python scripts/fetch_guardrail_models.py   (needs ``pip install huggingface_hub``)
"""

import os
import sys
from pathlib import Path

REPO_ID = "meta-llama/Llama-Prompt-Guard-2-22M"


def main() -> int:
    target = Path(os.getenv("PROMPT_GUARD_DIR") or "models/prompt-guard-2-22m")
    if (target / "config.json").is_file():
        print(f"already present: {target}")
        return 0
    token = os.getenv("HF_TOKEN")
    if not token:
        print("HF_TOKEN is not set; accept the licence on the model page and export a read token.", file=sys.stderr)
        return 2
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        print("huggingface_hub is not installed: pip install huggingface_hub", file=sys.stderr)
        return 2
    target.mkdir(parents=True, exist_ok=True)
    try:
        snapshot_download(repo_id=REPO_ID, local_dir=str(target), token=token)
    except Exception as exc:  # never echo the exception text: it can carry request headers
        print(f"download failed ({type(exc).__name__}); check the licence acceptance and token.", file=sys.stderr)
        return 1
    print(f"saved {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
