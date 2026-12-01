"""
Browser Agent Configuration & Environment Resolver.
Ensures browser-use repository path is properly registered and configured.
"""
import importlib
import sys
import os
from pathlib import Path
from typing import Any, Optional, Tuple
from config import (
    BROWSER_USE_REPO_DIR,
    BROWSER_TYPE,
    BROWSER_HEADLESS,
    BROWSER_TIMEOUT_SECONDS,
    BROWSER_LLM_MODEL
)

# Dynamically add the local browser-use repository to sys.path if not present
if BROWSER_USE_REPO_DIR.exists():
    repo_str = str(BROWSER_USE_REPO_DIR)
    if repo_str not in sys.path:
        sys.path.insert(0, repo_str)

def load_browser_use_classes() -> Optional[Tuple[Any, Any]]:
    """Dynamically loads (Agent, Browser) from optional browser_use when available."""
    try:
        browser_use = importlib.import_module("browser_use")
        return getattr(browser_use, "Agent"), getattr(browser_use, "Browser")
    except Exception:
        return None

def is_browser_use_available() -> bool:
    """Checks if the core browser_use module and its agent dependencies are importable."""
    return load_browser_use_classes() is not None

def get_browser_settings() -> dict:
    return {
        "browser_type": BROWSER_TYPE,
        "headless": BROWSER_HEADLESS,
        "timeout": BROWSER_TIMEOUT_SECONDS,
        "model": BROWSER_LLM_MODEL,
        "repo_path": str(BROWSER_USE_REPO_DIR)
    }
