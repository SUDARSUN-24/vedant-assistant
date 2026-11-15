"""Build the provider named in config/settings.json."""
from __future__ import annotations

from ai.base import AIProvider, ProviderError
from ai.echo import EchoProvider
from ai.gemini import GeminiProvider
from ai.ollama import OllamaProvider
from core.settings import Settings

PROVIDERS = ("ollama", "gemini", "echo")


def create_provider(settings: Settings) -> AIProvider:
    name = settings.provider
    if name == "ollama":
        return OllamaProvider(settings.ollama_host, settings.ollama_model, settings.request_timeout)
    if name == "gemini":
        return GeminiProvider(settings.gemini_model, settings.request_timeout)
    if name == "echo":
        return EchoProvider()
    raise ProviderError(
        f'Unknown provider "{name}" in config/settings.json. Choose one of: {", ".join(PROVIDERS)}.'
    )
