"""USD per million tokens, for Result.usage: (input, cache read, cache write, output).

Claude first-party API list prices as cached in Anthropic's docs on 2026-11-03. Cache writes are the 5-minute rate
(1.25x input). Cache reads are as published where Anthropic states them (Opus 5.5, Sonnet 5.5, Fable 5.2, Fable 5.1);
the rest use the general 0.1x of input. Claude Haiku 5.5 is priced at its rate for prompts up to 100K tokens (every
lite-locator call is far below that). Bedrock and Vertex price Claude differently, and other providers' models are not
listed: pass your own rates with TestRunner(prices=...) for those. A model that is not priced reports usd None, never a
guess; so is a bare alias such as "haiku", which names different models over time.
"""
import re

PRICES = {
    "claude-fable-5-2": (8.00, 0.20, 10.00, 40.00),
    "claude-fable-5-1": (10.00, 0.25, 12.50, 50.00),
    "claude-fable-5": (10.00, 1.00, 12.50, 50.00),
    "claude-opus-5-5": (4.00, 0.20, 5.00, 20.00),
    "claude-opus-5": (5.00, 0.50, 6.25, 25.00),
    "claude-opus-4-8": (5.00, 0.50, 6.25, 25.00),
    "claude-opus-4-7": (5.00, 0.50, 6.25, 25.00),
    "claude-opus-4-6": (5.00, 0.50, 6.25, 25.00),
    "claude-sonnet-5-5": (2.00, 0.10, 2.50, 10.00),
    "claude-sonnet-5": (2.00, 0.20, 2.50, 10.00),
    "claude-sonnet-4-6": (3.00, 0.30, 3.75, 15.00),
    "claude-haiku-5-5": (0.10, 0.01, 0.125, 0.50),
    "claude-haiku-4-5": (1.00, 0.10, 1.25, 5.00),
}


def model_key(name):
    """'us.anthropic.claude-haiku-4-5-20251001-v1:0' -> 'claude-haiku-4-5'; None when the name is not in the table."""
    if not name:
        return None
    n = str(name).lower().strip()
    n = re.sub(r"^.*?(?=claude-)", "", n)                  # provider prefixes: anthropic., us.anthropic., bedrock/...
    n = re.sub(r"[@:].*$", "", n)                          # vertex '@20251001', bedrock ':0'
    n = re.sub(r"-(?:\d{8}|v\d+)(?:-.*)?$", "", n)         # dated snapshots, '-v1'
    return n if n in PRICES else None      # exact: an unknown 'claude-opus-5-9' is not priced as claude-opus-5


def rates(name, prices=None):
    """(input, cache read, cache write, output) USD per million tokens for a model name, or None.
    prices: the caller's own table ({model name: rates}) or one rates tuple for every model; it wins over PRICES."""
    if prices is not None and not isinstance(prices, dict):
        return tuple(prices)
    if prices and name in prices:
        return tuple(prices[name])
    k = model_key(name)
    if prices and k in prices:
        return tuple(prices[k])
    return PRICES.get(k)


def usd(name, input_tokens, output_tokens, cache_read=0, cache_write=0, prices=None):
    """Cost of one call. input_tokens is the WHOLE prompt (cached parts included), as LangChain reports it."""
    r = rates(name, prices)
    if r is None:
        return None
    fresh = max(0, input_tokens - cache_read - cache_write)
    return (fresh * r[0] + cache_read * r[1] + cache_write * r[2] + output_tokens * r[3]) / 1e6
