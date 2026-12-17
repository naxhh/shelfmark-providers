"""Fixtures for the provider tests.

These tests import Shelfmark, so run them from a Shelfmark checkout (see the README).
"""

import sys

import pytest

from shelfmark import release_sources
from shelfmark.providers import loader


@pytest.fixture(autouse=True)
def _isolated_registries():
    """Each test sees the built-in registries as they were, whatever it loads."""
    release_sources._ensure_builtin_sources_registered()
    registries = loader._registries()
    snapshots = [dict(registry) for registry in registries]
    yield
    for registry, snapshot in zip(registries, snapshots, strict=True):
        registry.clear()
        registry.update(snapshot)
    for name in [n for n in sys.modules if n.startswith(loader.NAMESPACE)]:
        del sys.modules[name]
    loader._statuses.clear()
    loader._provider_source_names.clear()
