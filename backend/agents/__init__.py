"""LLM-backed analysis and synthesis agents."""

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
