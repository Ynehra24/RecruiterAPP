"""
Checks that the configured NVIDIA model replies with JSON.
Run from the notice_board folder:
    python test_model.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from openai import OpenAI

from notice_board.settings import NVIDIA_API_KEY, NVIDIA_MODEL

BASE_URL = "https://integrate.api.nvidia.com/v1"


def main() -> None:
    if not NVIDIA_API_KEY:
        print("NVIDIA_API_KEY is not set in .env")
        return

    print(f"Model: {NVIDIA_MODEL}")
    client = OpenAI(base_url=BASE_URL, api_key=NVIDIA_API_KEY, timeout=120, max_retries=0)

    try:
        resp = client.chat.completions.create(
            model=NVIDIA_MODEL,
            messages=[
                {"role": "system", "content": "Reply with one JSON object and nothing else."},
                {"role": "user", "content": 'Return exactly this JSON: {"ok": true}'},
            ],
            temperature=0.0,
            max_tokens=4000,
        )
    except Exception as exc:
        print(f"FAILED: {exc}")
        print("If this says 'model not found' (HTTP 404), copy the exact model ID from "
              "its page on build.nvidia.com and set NVIDIA_MODEL in .env.")
        return

    reply = resp.choices[0].message.content or ""
    print(f"Raw reply: {reply!r}")

    start, end = reply.find("{"), reply.rfind("}")
    try:
        data = json.loads(reply[start : end + 1]) if start != -1 and end >= start else None
    except json.JSONDecodeError:
        data = None

    if data and data.get("ok") is True:
        print("OK: the model returned the expected JSON.")
    elif not reply.strip():
        print("EMPTY REPLY: the model may have used its whole token budget on reasoning. "
              "Try raising max_tokens here and in llm.py.")
    else:
        print("NOT JSON: the reply didn't contain the expected object. "
              "The matcher retries with a stricter prompt, but check the reply above.")

    if resp.usage:
        print(f"Tokens used: {resp.usage.total_tokens}")


if __name__ == "__main__":
    main()