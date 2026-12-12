"""Minimal LLM client. Gemini via its REST API, with plain `requests` (no SDK),
so the HTTP side stays visible.

API shape (Gemini API, v1beta):
  POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent
  header  x-goog-api-key: <key>        (key in a header, never in the URL)
  body    {"contents": [{"role": "user", "parts": [{"text": ...}]}],
           "systemInstruction": {"parts": [{"text": ...}]},
           "generationConfig": {"temperature": 0, "responseMimeType": "application/json",
                                "responseSchema": {...}}}
  reply   candidates[0].content.parts[*].text  -> a JSON string matching the schema

Config (env vars or .streamlit/secrets.toml):
  GEMINI_API_KEY   required
  GEMINI_MODEL     optional, default below. Flash-Lite models are the cheapest and have a free tier.
                   Free-tier content may be used by Google to improve its products; we only send
                   public news text.

Anything that matches the LLMClient protocol (one method) can replace Gemini later.
"""
from __future__ import annotations

import json
import os
import time
from typing import Protocol

import requests

DEFAULT_GEMINI_MODEL = "gemini-3.1-flash-lite"
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"


class LLMError(Exception):
    """LLM call failed. Message is safe to show to the user (never contains the key)."""


class LLMClient(Protocol):
    model: str

    def generate_json(self, prompt: str, schema: dict, system: str | None = None) -> dict | list: ...


class GeminiClient:
    def __init__(self, api_key: str, model: str = DEFAULT_GEMINI_MODEL,
                 session: requests.Session | None = None, max_retries: int = 3):
        if not api_key:
            raise LLMError("GEMINI_API_KEY is not set.")
        self.api_key, self.model = api_key, model
        self.http = session or requests.Session()
        self.max_retries = max_retries

    def generate_json(self, prompt: str, schema: dict, system: str | None = None) -> dict | list:
        body: dict = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json",
                                 "responseSchema": schema},
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        url = f"{GEMINI_BASE}/models/{self.model}:generateContent"
        delay = 4.0
        for attempt in range(self.max_retries + 1):
            try:
                r = self.http.post(url, json=body, headers={"x-goog-api-key": self.api_key}, timeout=90)
            except requests.RequestException as e:
                if attempt == self.max_retries:
                    raise LLMError(f"Gemini unreachable ({e.__class__.__name__}).") from e
                time.sleep(delay)
                delay *= 2
                continue
            # 429 = rate limited (free tier has low per-minute limits); 500/503 = overloaded.
            if r.status_code in (429, 500, 503) and attempt < self.max_retries:
                time.sleep(delay)
                delay *= 2
                continue
            if r.status_code != 200:
                raise LLMError(_error_message(r))
            return _parse_reply(r)
        raise LLMError("Gemini request failed.")


def _error_message(r: requests.Response) -> str:
    try:
        err = r.json().get("error", {})
        msg = f"{err.get('status', '')} {err.get('message', '')}".strip()
    except ValueError:
        msg = r.text[:200]
    hints = {400: "bad request (check the model name)", 403: "key rejected or API not enabled",
             404: "model not found; set GEMINI_MODEL", 429: "rate limit or quota exceeded; wait and retry"}
    return f"Gemini HTTP {r.status_code}: {hints.get(r.status_code, '')}. {msg[:300]}"


def _parse_reply(r: requests.Response) -> dict | list:
    data = r.json()
    cands = data.get("candidates") or []
    if not cands:
        block = (data.get("promptFeedback") or {}).get("blockReason")
        raise LLMError(f"Gemini returned no answer{f' (blocked: {block})' if block else ''}.")
    parts = (cands[0].get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    if not text.strip():
        raise LLMError(f"Gemini returned an empty answer (finishReason={cands[0].get('finishReason')}).")
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise LLMError("Gemini's answer was not valid JSON.") from e


def get_client() -> GeminiClient | None:
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return None
    return GeminiClient(key, os.environ.get("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL)
