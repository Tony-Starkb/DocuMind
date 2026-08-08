import os

from core.analysis_engine import get_groq_model_name


def test_get_groq_model_name_uses_default(monkeypatch):
    monkeypatch.delenv("GROQ_MODEL_NAME", raising=False)
    assert get_groq_model_name() == "llama-3.1-8b-instant"


def test_get_groq_model_name_uses_override(monkeypatch):
    monkeypatch.setenv("GROQ_MODEL_NAME", "llama-3.3-70b-versatile")
    assert get_groq_model_name() == "llama-3.3-70b-versatile"
