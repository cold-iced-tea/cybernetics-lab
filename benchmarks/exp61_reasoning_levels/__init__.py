"""Exp 61: reasoning-levels benchmark harness (stdlib only, $0 / 0.00 CU by default).

Modules: ``datasets`` (read-only blind holdout loader + zero-leakage firewall),
``backends`` (Gemini API, open-weight vLLM/Colab, deterministic mock),
``runner`` (fail-closed spend caps + atomic resumable checkpoints),
``analysis`` (Wilson / exact McNemar / ThresholdBrierRule / ECE / Pareto) and ``cli``.
"""

__all__ = ["datasets", "backends", "runner", "analysis", "cli"]
