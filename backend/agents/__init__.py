"""LLM-backed page analysis and deterministic site synthesis."""

from backend.agents.analyzer import (
    AnalysisAuthorizationError,
    AnalysisConfigurationError,
    AnalysisResult,
    PageAnalyzer,
)
from backend.agents.synthesizer import (
    SiteSynthesizer,
    SynthesisAuthorizationError,
    SynthesisResult,
)

# Keep the package's supported analyzer and synthesizer symbols explicit for imports.
__all__ = [
    "AnalysisAuthorizationError",
    "AnalysisConfigurationError",
    "AnalysisResult",
    "PageAnalyzer",
    "SiteSynthesizer",
    "SynthesisAuthorizationError",
    "SynthesisResult",
]
