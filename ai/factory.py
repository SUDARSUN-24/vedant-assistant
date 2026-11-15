"""Build the provider named in config/settings.json."""
from __future__ import annotations

from ai.base import AIProvider, ProviderError
from ai.echo import EchoProvider
from core.settings import Settings

PROVIDERS = ("echo",)


def create_provider(settings: Settings) -> AIProvider:
    name = settings.provider
    if name == "echo":
        return EchoProvider()
    raise ProviderError(
        f'Unknown provider "{name}" in config/settings.json. Choose one of: {", ".join(PROVIDERS)}.'
    )
