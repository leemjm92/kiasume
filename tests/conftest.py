import pytest

from jobs_filter import config


@pytest.fixture(autouse=True)
def _no_local_config(monkeypatch, tmp_path_factory):
    """Tests see config.toml as committed, never this machine's config.local.toml."""
    monkeypatch.setattr(config, "LOCAL_CONFIG", tmp_path_factory.getbasetemp() / "no-local-config.toml")
