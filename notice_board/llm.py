import logging
import threading
import time

from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI

from notice_board.settings import NVIDIA_API_KEY, NVIDIA_MODEL

log = logging.getLogger("notice-board")

BASE_URL = "https://integrate.api.nvidia.com/v1"
MAX_ATTEMPTS = 4
INITIAL_BACKOFF = 5
REQUEST_TIMEOUT = 120      # reasoning models can be slow
MAX_OUTPUT_TOKENS = 12000  # reasoning uses a large share before the JSON  

# Running totals for per-cycle logging.
usage = {"calls": 0, "tokens": 0}
_lock = threading.Lock()

_client = None


class LLMError(Exception):
    pass


def _get_client() -> OpenAI:
    global _client
    with _lock:
        if _client is None:
            if not NVIDIA_API_KEY:
                raise LLMError("NVIDIA_API_KEY is not set in .env")
            # max_retries=0: retries are handled below so there is one retry policy.
            _client = OpenAI(
                base_url=BASE_URL,
                api_key=NVIDIA_API_KEY,
                timeout=REQUEST_TIMEOUT,
                max_retries=0,
            )
        return _client


def chat_text(system: str, user: str) -> str:
    """Send one chat request and return the reply text. Retries on 429, 5xx and network errors."""
    client = _get_client()
    delay = INITIAL_BACKOFF
    last_error = None

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            resp = client.chat.completions.create(
                model=NVIDIA_MODEL,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                temperature=0.2,
                max_tokens=MAX_OUTPUT_TOKENS,
            )
        except APIStatusError as exc:
            last_error = exc
            if exc.status_code == 429 or exc.status_code >= 500:
                log.warning("LLM HTTP %s (attempt %d/%d), retrying in %ds",
                            exc.status_code, attempt, MAX_ATTEMPTS, delay)
                time.sleep(delay)
                delay *= 2
                continue
            # 404 (model not found) and 401 (bad key) won't fix themselves.
            raise LLMError(f"HTTP {exc.status_code}: {str(exc.message)[:200]}") from exc
        except (APIConnectionError, APITimeoutError) as exc:
            last_error = exc
            log.warning("LLM connection problem (attempt %d/%d), retrying in %ds",
                        attempt, MAX_ATTEMPTS, delay)
            time.sleep(delay)
            delay *= 2
            continue

        with _lock:
            usage["calls"] += 1
            if resp.usage and resp.usage.total_tokens:
                usage["tokens"] += resp.usage.total_tokens
        choice = resp.choices[0]
        text = choice.message.content or ""
        if "{" not in text:
            log.warning("LLM reply had no JSON (finish_reason=%s, chars=%d): %r",
                        choice.finish_reason, len(text), text[:200])
        return text

    raise LLMError(f"failed after {MAX_ATTEMPTS} attempts: {last_error}")