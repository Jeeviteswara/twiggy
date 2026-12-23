import importlib

from app import config


def test_pasted_line_breaks_and_quotes_are_removed(monkeypatch):
    """A line break pasted after DATABASE_URL stopped the first deployment from starting."""
    monkeypatch.setenv("DATABASE_URL", ' "postgresql://u:p@host/db?channel_binding=require"\n')
    monkeypatch.setenv("LLM_API_KEY", "key\r\n")
    monkeypatch.setenv("LLM_PROVIDER", "Gemini\n")
    try:
        importlib.reload(config)
        assert config.DATABASE_URL == "postgresql://u:p@host/db?channel_binding=require"
        assert config.LLM_API_KEY == "key"
        assert config.LLM_PROVIDER == "gemini" and config.LLM_MODELS
    finally:
        monkeypatch.undo()
        importlib.reload(config)
