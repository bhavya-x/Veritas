"""Graph RAG answer generation for Veritas.

Takes the subgraph produced by :class:`veritas.retrieval.HybridRetriever`
(typed triples plus raw text chunks) and asks a Large Language Model to write a
grounded, cited natural-language answer.

Design notes
------------
* **Provider-agnostic.** :class:`LLMProvider` is a tiny interface. Two
  implementations ship: :class:`OllamaProvider` (local, free, no API key) and
  :class:`OpenAICompatibleProvider` (OpenAI or any server speaking the same
  ``/v1/chat/completions`` protocol, e.g. Groq, LM Studio, vLLM).
* **Standard library only.** HTTP is done with ``urllib`` so this module imports
  without installing anything and can be used by the demo server directly.
* **Explainable.** Facts and passages are numbered in the prompt (``F1``, ``P1``)
  and the model is told to cite them. The numbered context is returned with the
  answer so the UI can show exactly what each citation refers to.

Configuration (environment variables)
-------------------------------------
``VERITAS_LLM_BACKEND``   ``ollama`` (default) or ``openai``
``OLLAMA_HOST``           default ``http://127.0.0.1:11434``
``OLLAMA_MODEL``          default ``llama3.2:3b``
``OPENAI_API_KEY``        required for the ``openai`` backend
``OPENAI_BASE_URL``       default ``https://api.openai.com/v1``
``OPENAI_LLM_MODEL``      default ``gpt-4o-mini``
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "You are Veritas, an assistant that answers questions about an organisation "
    "using ONLY the knowledge-graph facts and document passages provided.\n"
    "Rules:\n"
    "1. Use only the provided context. If it does not contain the answer, say "
    "you could not find it in the knowledge base.\n"
    "2. Cite the supporting items inline using their ids, for example [F2] or [P1].\n"
    "3. Copy names exactly as they are written in the context (for example, full "
    "person names); never abbreviate or alter them.\n"
    "4. End every sentence with the citation id(s) that support it.\n"
    "5. Reply in English only. Answer in one to three complete sentences, starting with "
    "the answer itself."
)


class LLMError(RuntimeError):
    """Raised when the language model cannot be reached or returns an error."""


# ===========================================================================
# Providers
# ===========================================================================
class LLMProvider(ABC):
    """Minimal chat-completion interface."""

    #: Human-readable model name, shown in the UI.
    model: str

    @abstractmethod
    def chat(self, system: str, user: str) -> str:
        """Return the model's reply for a system + user message pair."""

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if the backend is reachable and ready."""


def _post_json(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float) -> dict[str, Any]:
    """POST JSON and decode the JSON response, raising :class:`LLMError` on failure."""
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise LLMError(f"LLM server returned HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        raise LLMError(f"Could not reach the LLM server at {url}: {exc}") from exc


class OllamaProvider(LLMProvider):
    """Local models served by Ollama (https://ollama.com). Free, no API key."""

    def __init__(self, model: str | None = None, host: str | None = None, timeout: float = 180.0) -> None:
        self.model = model or os.getenv("OLLAMA_MODEL", "llama3.2:3b")
        self.host = (host or os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")).rstrip("/")
        self.timeout = timeout

    def chat(self, system: str, user: str) -> str:
        data = _post_json(
            f"{self.host}/api/chat",
            {
                "model": self.model,
                "stream": False,
                "options": {"temperature": 0.1, "num_predict": 320},
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
            headers={},
            timeout=self.timeout,
        )
        try:
            return data["message"]["content"].strip()
        except (KeyError, TypeError) as exc:
            raise LLMError(f"Unexpected Ollama response: {str(data)[:200]}") from exc

    def is_available(self) -> bool:
        """True if the server answers and the configured model is pulled."""
        try:
            with urllib.request.urlopen(f"{self.host}/api/tags", timeout=2) as response:
                tags = json.loads(response.read().decode("utf-8"))
        except Exception:  # noqa: BLE001 - any failure means "not available"
            return False
        names = {m.get("name", "") for m in tags.get("models", [])}
        return self.model in names or f"{self.model}:latest" in names


class OpenAICompatibleProvider(LLMProvider):
    """OpenAI, or any server implementing the same chat-completions protocol."""

    def __init__(self, model: str | None = None, api_key: str | None = None,
                 base_url: str | None = None, timeout: float = 60.0) -> None:
        self.model = model or os.getenv("OPENAI_LLM_MODEL", "gpt-4o-mini")
        self.api_key = api_key or os.getenv("OPENAI_API_KEY", "")
        self.base_url = (base_url or os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        self.timeout = timeout

    def chat(self, system: str, user: str) -> str:
        if not self.api_key:
            raise LLMError("OPENAI_API_KEY is not set.")
        data = _post_json(
            f"{self.base_url}/chat/completions",
            {
                "model": self.model,
                "temperature": 0.1,
                "max_tokens": 320,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout=self.timeout,
        )
        try:
            return data["choices"][0]["message"]["content"].strip()
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"Unexpected LLM response: {str(data)[:200]}") from exc

    def is_available(self) -> bool:
        return bool(self.api_key)


def get_llm_provider() -> LLMProvider:
    """Return the provider selected by ``VERITAS_LLM_BACKEND`` (default: ollama)."""
    backend = os.getenv("VERITAS_LLM_BACKEND", "ollama").strip().lower()
    if backend == "openai":
        return OpenAICompatibleProvider()
    if backend == "ollama":
        return OllamaProvider()
    raise ValueError(f"Unknown VERITAS_LLM_BACKEND '{backend}'. Use 'ollama' or 'openai'.")


# ===========================================================================
# Prompt construction + answer generation
# ===========================================================================
@dataclass
class GeneratedAnswer:
    """The answer plus everything needed to explain it."""

    query: str
    answer: str
    mode: str                      # "llm" or "facts-only"
    model: str
    latency_seconds: float
    facts: dict[str, dict[str, Any]] = field(default_factory=dict)      # "F1" -> triple
    passages: dict[str, dict[str, Any]] = field(default_factory=dict)   # "P1" -> chunk
    cited: list[str] = field(default_factory=list)                      # ids the answer used
    warning: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query, "answer": self.answer, "mode": self.mode,
            "model": self.model, "latency_seconds": round(self.latency_seconds, 2),
            "facts": self.facts, "passages": self.passages, "cited": self.cited,
            "warning": self.warning,
        }


def build_context(subgraph: dict[str, Any], max_facts: int = 14, max_passages: int = 3):
    """Number the retrieved triples and chunks so the model can cite them."""
    facts = {
        f"F{i}": t for i, t in enumerate(subgraph.get("triples", [])[:max_facts], start=1)
    }
    passages = {
        f"P{i}": c for i, c in enumerate(subgraph.get("entry_chunks", [])[:max_passages], start=1)
    }
    return facts, passages


def build_user_prompt(query: str, facts: dict, passages: dict) -> str:
    """Render the numbered context and question into the user message."""
    fact_lines = [
        f"[{fid}] {t['head']} {t['relationship'].replace('_', ' ').lower()} {t['tail']}"
        for fid, t in facts.items()
    ] or ["(none)"]
    passage_lines = [f"[{pid}] {c['text']}" for pid, c in passages.items()] or ["(none)"]
    return (
        "KNOWLEDGE-GRAPH FACTS:\n" + "\n".join(fact_lines)
        + "\n\nDOCUMENT PASSAGES:\n" + "\n\n".join(passage_lines)
        + f"\n\nQUESTION: {query}\nANSWER:"
    )


def extract_citations(answer: str, facts: dict, passages: dict) -> list[str]:
    """Return the ids (in order of first use) that the answer actually cites."""
    import re

    valid = set(facts) | set(passages)
    seen: list[str] = []
    for match in re.findall(r"\b([FP]\d+)\b", answer):
        if match in valid and match not in seen:
            seen.append(match)
    return seen


def facts_only_answer(facts: dict) -> str:
    """Deterministic answer built straight from the retrieved triples."""
    if not facts:
        return "I could not find anything relevant to that question in the knowledge base."
    lines = [f"{t['head']} {t['relationship'].replace('_', ' ').lower()} {t['tail']} [{fid}]"
             for fid, t in list(facts.items())[:6]]
    return "Based on the knowledge graph: " + "; ".join(lines) + "."


class AnswerGenerator:
    """Turns a retrieved subgraph into a cited natural-language answer."""

    def __init__(self, provider: LLMProvider | None = None) -> None:
        self.provider = provider or get_llm_provider()

    def generate(self, subgraph: dict[str, Any]) -> GeneratedAnswer:
        """Generate an answer for ``RetrievedSubgraph.to_dict()`` output.

        If the language model cannot be reached the result falls back to a
        deterministic answer built from the retrieved facts, with ``mode`` set to
        ``"facts-only"`` and a ``warning`` explaining why, so the caller can
        always tell which path produced the text.
        """
        query = subgraph.get("query", "")
        facts, passages = build_context(subgraph)
        started = time.perf_counter()
        try:
            text = self.provider.chat(SYSTEM_PROMPT, build_user_prompt(query, facts, passages))
            mode, warning = "llm", None
        except LLMError as exc:
            logger.warning("LLM unavailable, using facts-only answer: %s", exc)
            text, mode, warning = facts_only_answer(facts), "facts-only", str(exc)
        return GeneratedAnswer(
            query=query, answer=text, mode=mode, model=self.provider.model,
            latency_seconds=time.perf_counter() - started,
            facts=facts, passages=passages,
            cited=extract_citations(text, facts, passages), warning=warning,
        )
