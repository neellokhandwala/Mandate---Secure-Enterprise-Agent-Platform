"""LLM factory: LLM_PROVIDER=fake | fake-adversarial | any LangChain provider (openai, anthropic, ...)."""

from __future__ import annotations

from agent_api.llm.base import LLM
from agent_api.llm.fake import AdversarialLLM, ScriptedLLM


def make_llm(provider: str, model: str) -> LLM:
    if provider == "fake":
        return ScriptedLLM()
    if provider == "fake-adversarial":
        return AdversarialLLM()
    from agent_api.llm.real import LangChainLLM

    return LangChainLLM(provider, model)


def is_fake(llm: LLM) -> bool:
    return llm.provider == "fake"
