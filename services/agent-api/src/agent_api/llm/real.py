"""Real LLM via LangChain's provider-agnostic init_chat_model (LLM_PROVIDER / LLM_MODEL)."""

from __future__ import annotations

import json
import time
from typing import Any

from langchain.chat_models import init_chat_model
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from agent_api.llm.base import Usage, estimate_tokens


class LangChainLLM:
    def __init__(self, provider: str, model: str) -> None:
        self.provider = provider
        self.model = model
        self._chat = init_chat_model(model, model_provider=provider, temperature=0, timeout=60, max_retries=2)

    async def structured(
        self, task: str, system: str, payload: dict[str, Any], schema: type[BaseModel]
    ) -> tuple[BaseModel, Usage]:
        user = json.dumps(payload, ensure_ascii=False, default=str)
        runnable = self._chat.with_structured_output(schema, include_raw=True, method="function_calling")
        t0 = time.perf_counter()
        out = await runnable.ainvoke([SystemMessage(system), HumanMessage(user)])
        latency = int((time.perf_counter() - t0) * 1000)
        if out.get("parsing_error") or out.get("parsed") is None:
            raise ValueError(f"LLM returned unparseable output for task {task}")
        meta = getattr(out.get("raw"), "usage_metadata", None) or {}
        usage = Usage(
            task=task,
            model=self.model,
            input_tokens=int(meta.get("input_tokens") or estimate_tokens(system + user)),
            output_tokens=int(meta.get("output_tokens") or estimate_tokens(out["parsed"].model_dump_json())),
            estimated=not meta,
            latency_ms=latency,
        )
        return out["parsed"], usage
