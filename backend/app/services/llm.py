"""The one place that knows how to reach a language model.

WHY THIS MODULE EXISTS. Five call sites -- AI Insights (two paths), the market
news translator, the Six Sigma project picker and Why-Why (two paths) -- each
built their own OpenAI client from three settings and each appended "/v1" to the
base URL by hand. That is five chances to drift, and the estate has now changed
gateway twice: a LiteLLM proxy, then the on-premise BAL-AI Qwen deployment, and
now back to LiteLLM with a key that actually has a model behind it. Each move
touched every one of those five sites. The next one touches this file.

THE GATEWAY, AS OF 22 DECEMBER 2026. A LiteLLM proxy on 80.9.2.70:4000 holding
the company's real OpenAI and Anthropic keys in its own vault; we hold a virtual
key that is budgeted and metered per team. The virtual key is restricted to the
models an admin allows it -- ours lists exactly one, gpt-6-luna-prod, verified
by asking the gateway:

    GET /models  ->  {"data": [{"id": "gpt-6-luna-prod", ...}]}

A MODEL NAME OUTSIDE THAT LIST IS A HARD FAILURE, NOT A DEGRADATION. This is the
single most important difference from the Qwen deployment it replaces. BAL-AI
aliased any unknown model id to qwen3-32b, so a typo in QWEN_MODEL still produced
an answer and nobody found out. LiteLLM returns 401 or 404 instead. Everything
downstream must therefore surface the failure rather than quietly serve nothing,
which is what classify_llm_error below is for.

base_url is stored WITHOUT the trailing /v1 and the clients here add it. Both
shapes were measured against the live gateway on 22 December 2026 and both
answer 200, so this is a convention rather than a requirement -- but it is the
convention the old settings used, so an operator copying a base URL between the
two .env files cannot get it subtly wrong.
"""
from __future__ import annotations

import httpx
from openai import AsyncOpenAI, OpenAI

from app.config import get_settings

# Measured against the live gateway on 22 December 2026: a one-line answer came
# back in 1.5-4.2s, and the insights prompt (~2400 output tokens) in well under
# a minute. These are per-request ceilings for a dead connection, not budgets.
DEFAULT_TIMEOUT = 120.0

# ── max_tokens IS NOT AN OUTPUT BUDGET ON THIS MODEL ─────────────────────────
# gpt-6-luna-prod is a REASONING model. It generates hidden reasoning tokens
# before any visible text, and max_tokens caps the two TOGETHER. Run out inside
# the reasoning and the call returns finish_reason="length" with an EMPTY
# message -- a 200, a billed request, and nothing on screen.
#
# This is not theoretical. Measured on 22 December 2026 with the real AI
# Insights prompt (3,210 prompt tokens) at the max_tokens=2400 the Qwen
# deployment used:
#
#   max_tokens=2400 -> finish=length, reasoning=2400, VISIBLE = 0 characters
#   max_tokens=6000 -> finish=stop,   reasoning=2854, visible = 2,984 chars
#
# So every max_tokens in this codebase was sized for a model that had no
# reasoning phase, and every one of them had to go up. Size them as
#     expected visible output + the reasoning ceiling below + margin.
# A high ceiling is free when it is not reached: the gateway bills tokens
# generated, not tokens allowed.
#
# REASONING_EFFORT is why the ceiling can stay sane. Measured on the same
# prompt, same output quality, all six sections filled either way:
#
#   effort=low     330 reasoning tokens   10.5s
#   effort=medium  2,201                  23.7s
#   unset          2,565                  24.9s
#
# "low" is the right setting for what these panels actually ask for: reading a
# table of figures and writing them up. It is not a mathematics problem, and
# the arithmetic that does appear is a difference or a percentage. Every figure
# in the low-effort briefing was checked against the source data and matched
# exactly. If a future panel needs genuine multi-step reasoning, pass a
# different effort at that call site rather than raising it here for all.
REASONING_EFFORT = "low"


def configured() -> bool:
    """True when a key is present. A caller with nothing to say to the model
    should say so to the user rather than raise -- see market.translate_news."""
    cfg = get_settings()
    return bool(cfg.litellm_api_key and cfg.litellm_base_url)


def model() -> str:
    return get_settings().litellm_model


def base_url() -> str:
    """The gateway root as configured, no /v1. For messages, not for calls."""
    return get_settings().litellm_base_url


def _url() -> str:
    return get_settings().litellm_base_url.rstrip("/") + "/v1"


def client(timeout: float | httpx.Timeout = DEFAULT_TIMEOUT,
           max_retries: int = 2) -> OpenAI:
    """A synchronous client pointed at the gateway.

    max_retries defaults to 2 because the proxy sits between us and the
    provider, so a transient 429 or 502 is one more hop's worth of likely than
    it would be calling the provider directly. The SDK backs off on its own.
    """
    cfg = get_settings()
    return OpenAI(base_url=_url(), api_key=cfg.litellm_api_key,
                  timeout=timeout, max_retries=max_retries)


def aclient(timeout: float | httpx.Timeout = DEFAULT_TIMEOUT,
            max_retries: int = 2) -> AsyncOpenAI:
    """The async twin of client(), same defaults."""
    cfg = get_settings()
    return AsyncOpenAI(base_url=_url(), api_key=cfg.litellm_api_key,
                       timeout=timeout, max_retries=max_retries)


# ── failure classification ───────────────────────────────────────────────────
# The panels used to report every failure as "the LLM API may be unreachable",
# which sends whoever reads it to check the network. On 2 September 2026 the
# real cause was none of that: the gateway was alive, the key was valid, and
# /v1/models listed models for it -- but /chat/completions rejected every one.
# A wrong diagnosis on screen costs more time than no diagnosis, so each of the
# codes the gateway's own developer guide documents gets its own sentence, and
# each sentence names the thing to go and change.
def classify_llm_error(e: Exception,
                       model_name: str | None = None,
                       url: str | None = None) -> str:
    """A sentence a mine engineer can act on, from an exception they cannot.

    model_name and url are optional so a caller that has them (the insights
    router passes the pair it used) can be exact, while a caller that does not
    still gets the configured values rather than a blank.
    """
    cfg = get_settings()
    model_name = model_name or cfg.litellm_model
    url = url or cfg.litellm_base_url
    name = type(e).__name__
    msg = str(e)
    status = getattr(e, "status_code", None)

    if not cfg.litellm_api_key:
        return ("No AI gateway key is configured, so the narrative cannot be "
                "generated. Set LITELLM_API_KEY in the .env file the backend "
                "reads, and restart the backend.")

    # 404, or LiteLLM's own wording. The key is fine; the name is not served.
    if (status == 404 or "model_not_found" in msg
            or "Invalid model name" in msg or "does not exist" in msg):
        return (f"The gateway at {url} does not serve a model named "
                f"'{model_name}'. The key is valid and the gateway is up -- the "
                f"name is wrong or the deployment is not registered. Ask the "
                f"gateway administrator for the correct name and put it in "
                f"LITELLM_MODEL.")

    # 403 is the one the virtual key produces most often, and it is NOT the
    # same as 404: the model exists on the proxy, this key just may not call it.
    if status == 403 or "not allowed" in msg.lower():
        return (f"This gateway key is not allowed to call '{model_name}'. The "
                f"model exists on {url} but the key's allow-list does not "
                f"include it. Ask the gateway administrator to add it, or use "
                f"a model the key already has.")

    if name == "AuthenticationError" or status == 401:
        return (f"The gateway at {url} rejected the API key. Check "
                f"LITELLM_API_KEY -- a virtual key can also be revoked or "
                f"expired at the gateway end, which looks identical from here.")

    # LiteLLM reports a spent budget as 429, so the two cases arrive together
    # and only the text separates them. They need opposite responses: one is
    # "wait", the other is "nobody is coming unless you ask for more budget".
    if name == "RateLimitError" or status == 429:
        if "budget" in msg.lower():
            return ("The team's monthly AI budget on the gateway is spent, so "
                    "the gateway is refusing calls. This will not clear by "
                    "retrying -- ask the gateway administrator to raise the "
                    "budget, or wait for the monthly reset.")
        return ("The gateway is rate-limiting this key. Try again in a minute; "
                "if it persists the key's requests-per-minute limit is set "
                "lower than this screen needs.")

    if name in ("APIConnectionError", "APITimeoutError") or "Connection" in name:
        return (f"Could not reach the AI gateway at {url}. Check that the host "
                f"is up and reachable from the backend -- "
                f"`curl {url}/health/liveliness` answers \"I'm alive!\" when it "
                f"is.")

    if status is not None and 500 <= status < 600:
        return (f"The AI gateway at {url} returned a server error ({status}). "
                f"That is the gateway or the provider behind it, not this "
                f"dashboard. Try again shortly; if it persists, tell the "
                f"gateway administrator.")

    return f"{name}: {msg}"
