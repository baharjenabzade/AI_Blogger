"""Provider-agnostic LLM access through LiteLLM.

Code asks for a *role* ("writer", "reasoner", "fast"), never a model name. Models are set
in config/settings.yaml or per company, so moving from free to stronger models is config-only.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import logging
import re
from pathlib import Path
from string import Template

from pydantic import BaseModel

from .config import LLMSettings
from .workspace import Workspace

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


class LLM:
    def __init__(self, settings: LLMSettings, cache_dir: Path | None = None):
        self.settings = settings
        # Saved answers (one file per prompt). A resumed run reuses them instead of paying again.
        self.cache_dir = cache_dir

    @classmethod
    def for_workspace(cls, ws: Workspace) -> "LLM":
        base = ws.settings.llm
        return cls(ws.profile.llm.apply(base) if ws.profile.llm else base)

    def model_for(self, role: str) -> str:
        try:
            return self.settings.roles[role]
        except KeyError:
            raise LLMError(f"No model configured for role '{role}'") from None

    def complete(self, prompt: str, role: str = "fast", system: str | None = None,
                 json_mode: bool = False) -> str:
        """Send one prompt. Tries the role's model, then each fallback in order."""
        cache_file = None
        if self.cache_dir is not None:
            key = hashlib.sha1(f"{role}\n{json_mode}\n{system}\n{prompt}".encode()).hexdigest()
            cache_file = self.cache_dir / f"{key}.txt"
            if cache_file.exists():
                return cache_file.read_text(encoding="utf-8")
        text = self._call(prompt, role, system, json_mode)
        if cache_file is not None:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(text, encoding="utf-8")
        return text

    def _call(self, prompt: str, role: str, system: str | None, json_mode: bool) -> str:
        import litellm  # imported lazily: heavy import, not needed for config/tests

        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        litellm.suppress_debug_info = True
        litellm.drop_params = True  # skip settings a model doesn't support instead of failing
        logging.getLogger("LiteLLM").setLevel(logging.ERROR)
        candidates = list(dict.fromkeys([self.model_for(role), *self.settings.fallbacks]))
        candidates = [m for m in candidates if provider_available(m)]
        if not candidates:
            raise LLMError("No usable model: add an API key to .env (see .env.example)")
        last_err: Exception | None = None
        for model in candidates:
            for attempt in range(self.settings.max_retries + 1):
                try:
                    kwargs = dict(model=model, messages=messages, timeout=self.settings.timeout_seconds)
                    if not model.startswith("gemini/"):  # Gemini 3+ rejects or deprecates temperature
                        kwargs["temperature"] = self.settings.temperature
                    if json_mode:
                        kwargs["response_format"] = {"type": "json_object"}
                    resp = litellm.completion(**kwargs)
                    text = resp.choices[0].message.content or ""
                    if text.strip():
                        return text
                    raise LLMError("empty response")
                except Exception as e:  # rate limits, outages, flaky network
                    last_err = e
                    busy = type(e).__name__ == "ServiceUnavailableError"  # "high demand": try another model
                    if _permanent(e) or attempt == self.settings.max_retries or (busy and attempt >= 1):
                        log.warning("Model %s failed: %s", model, _short(e))
                        break
                    wait = RETRY_WAITS[min(attempt, len(RETRY_WAITS) - 1)]
                    log.info("Model %s error (%s); retrying in %ss", model, _short(e), wait)
                    time.sleep(wait)
        raise LLMError(f"All models failed for role '{role}': {_short(last_err)}")

    def complete_json(self, prompt: str, schema: type[BaseModel], role: str = "fast",
                      system: str | None = None) -> BaseModel:
        """Ask for JSON and validate it against a Pydantic model. On invalid output, asks once
        more with the validation error so the model can correct itself."""
        raw = self.complete(prompt, role=role, system=system, json_mode=True)
        try:
            return schema.model_validate(extract_json(raw))
        except (ValueError, LLMError) as e:
            log.info("Invalid JSON from model (%s); asking it to fix", _short(e))
            fix = (f"{prompt}\n\nYour previous answer was invalid: {str(e)[:800]}\n"
                   "Return ONLY valid JSON matching the schema.")
            return schema.model_validate(extract_json(self.complete(fix, role=role, system=system,
                                                                    json_mode=True)))


RETRY_WAITS = [5, 15, 40]   # seconds between attempts on the same model

_PROVIDER_KEYS = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY", "anthropic": "ANTHROPIC_API_KEY",
                  "openai": "OPENAI_API_KEY", "openrouter": "OPENROUTER_API_KEY"}


def provider_available(model: str) -> bool:
    """False when the model's provider needs an API key that isn't set (skip, don't error).
    Ollama (local) is kept only if OLLAMA_API_BASE is set."""
    provider = model.split("/", 1)[0]
    if provider == "ollama":
        return bool(os.getenv("OLLAMA_API_BASE")) and _ollama_up(os.getenv("OLLAMA_API_BASE", ""))
    env = _PROVIDER_KEYS.get(provider)
    return bool(os.getenv(env)) if env else True


def _ollama_up(base: str) -> bool:
    import httpx

    try:
        return httpx.get(base, timeout=2).status_code < 500
    except httpx.HTTPError:
        return False


def _permanent(e: Exception) -> bool:
    """Errors that won't fix themselves by retrying the same model."""
    name = type(e).__name__
    return name in {"NotFoundError", "AuthenticationError", "BadRequestError", "UnsupportedParamsError"} and "403" not in str(e)  # Google 403 pages are intermittent here


def _short(e: Exception | None) -> str:
    if e is None:
        return "unknown error"
    msg = re.sub(r"<[^>]+>|\s+", " ", str(e))
    return f"{type(e).__name__}: {msg[:160].strip()}"


def extract_json(text: str):
    """Parse JSON even if a model wraps it in ```json fences or adds prose around it."""
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fenced:
        text = fenced.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = min((i for i in (text.find("{"), text.find("[")) if i != -1), default=-1)
        if start == -1:
            raise LLMError("Model returned no JSON") from None
        end = max(text.rfind("}"), text.rfind("]"))
        return json.loads(text[start : end + 1])


def render(template: str, **values) -> str:
    """Fill a prompt template. Uses $name placeholders so JSON braces need no escaping."""
    return Template(template).safe_substitute(**{k: _fmt(v) for k, v in values.items()})


def _fmt(v) -> str:
    if isinstance(v, BaseModel):
        return v.model_dump_json(indent=2)
    if isinstance(v, (list, dict)):
        return json.dumps(v, indent=2, ensure_ascii=False, default=str)
    return str(v)
