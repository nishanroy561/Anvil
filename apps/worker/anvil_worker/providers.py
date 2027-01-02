"""LLM provider resolution for judges and target generation (ADR-0016, ADR-0020).

Routes `claude*` -> Anthropic, `gemini*` -> Google, `groq/*` -> Groq (prefix
stripped). Keys come from `load_env()`; missing keys raise `RuntimeError` so
callers can record an item-level error.
"""

import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)

NO_KEY_ERROR = "no judge key configured"

PROVIDERS = [
    ("ANTHROPIC_API_KEY", ("claude",), "claude-sonnet-5"),
    ("GOOGLE_API_KEY", ("gemini",), "gemini-2.5-flash"),
    ("GROQ_API_KEY", ("groq/",), "groq/llama-3.3-70b-versatile"),
]

GROQ_PREFIX = "groq/"

_env_loaded = False


def load_env() -> None:
    """Load repo-root `.env` into `os.environ` once (existing env vars win)."""
    global _env_loaded
    if _env_loaded:
        return
    _env_loaded = True

    root = Path(__file__).resolve().parents[3] / ".env"
    if not root.exists():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(root, override=False)
        log.info("loaded environment from %s", root)
    except ImportError:
        log.warning("python-dotenv not installed; %s not loaded", root)


def provider_for(model: str | None) -> tuple[str, str] | None:
    """(env var, model) for an explicit model name, or None if unrecognised."""
    if not model:
        return None
    lowered = model.lower()
    for env_var, prefixes, _default in PROVIDERS:
        if any(lowered.startswith(p) for p in prefixes):
            return env_var, model
    return None


def default_provider() -> tuple[str, str] | None:
    """First provider in `PROVIDERS` with a key present."""
    for env_var, _prefixes, default_model in PROVIDERS:
        if os.getenv(env_var):
            return env_var, default_model
    return None


def resolved_model(model: str | None) -> str | None:
    """The model that `build_chat_model` uses when it is asked for `model`."""
    load_env()
    resolved = provider_for(model) or default_provider()
    return resolved[1] if resolved else model


def _missing_provider(package: str, exc: Exception) -> RuntimeError:
    return RuntimeError(
        f"{package} is not installed in this worker. LLM judges need the "
        f"'judges' extra: rebuild with WORKER_EXTRAS=[judges,otel] "
        f"(docker compose build worker), or `pip install -e apps/worker[judges]` "
        f"when running from a checkout. Deterministic graders need none of this. "
        f"({exc})"
    )


def build_chat_model(model: str | None, **kwargs):
    """Construct a LangChain chat model for `model`, or raise `RuntimeError`."""
    load_env()

    resolved = provider_for(model) or default_provider()
    if resolved is None:
        raise RuntimeError(NO_KEY_ERROR)

    env_var, model_name = resolved
    if not os.getenv(env_var):
        raise RuntimeError(f"{NO_KEY_ERROR} ({env_var} is unset for model {model_name!r})")

    if env_var == "ANTHROPIC_API_KEY":
        try:
            from langchain_anthropic import ChatAnthropic
        except ImportError as exc:
            raise _missing_provider("langchain-anthropic", exc) from exc
        # No temperature: current Claude models reject non-default sampling
        # parameters, and the judge wants determinism anyway.
        return ChatAnthropic(model=model_name, max_tokens=kwargs.get("max_tokens", 1024))

    if env_var == "GROQ_API_KEY":
        try:
            from langchain_groq import ChatGroq
        except ImportError as exc:
            raise _missing_provider("langchain-groq", exc) from exc
        # Strip only the groq/ prefix; model IDs may contain slashes (e.g. openai/gpt-oss-120b).
        return ChatGroq(
            model=model_name[len(GROQ_PREFIX) :],
            max_tokens=kwargs.get("max_tokens", 1024),
        )

    try:
        from langchain_google_genai import ChatGoogleGenerativeAI
    except ImportError as exc:
        raise _missing_provider("langchain-google-genai", exc) from exc
    return ChatGoogleGenerativeAI(
        model=model_name,
        max_output_tokens=kwargs.get("max_tokens", 1024),
    )
