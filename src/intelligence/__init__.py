"""
VoiceMate Intelligence Engine Package.
Provides hybrid intent classification, context management, Ollama Qwen integration,
action verification, and safety guards.
"""
from src.intelligence.intent_engine import Intent, IntentEngine
from src.intelligence.fast_router import FastCommandRouter
from src.intelligence.context_manager import ContextManager
from src.intelligence.ollama_client import OllamaClient
from src.intelligence.action_verifier import ActionVerifier
from src.intelligence.safety_guard import SafetyGuard

__all__ = [
    "Intent",
    "IntentEngine",
    "FastCommandRouter",
    "ContextManager",
    "OllamaClient",
    "ActionVerifier",
    "SafetyGuard",
    "HybridDecisionEngine",
]


def __getattr__(name: str):
    if name == "HybridDecisionEngine":
        from src.intelligence.decision_engine import HybridDecisionEngine
        return HybridDecisionEngine
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
