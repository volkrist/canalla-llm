"""Free preflight for a paid LIVE run: refuse a mock or incomplete provider configuration.

The first paid attempt in the previous session ran with `LLM_PROVIDER=mock`. The Pod then started
only `start-llm.sh`, never the runtime that publishes the gateway port, and the readiness loop could
only time out. This module is the guard the harness calls *before* creating anything.
"""

from __future__ import annotations


def config_errors(settings, *, datacenter: str = "", volume_id: str = "") -> list[str]:
    errors: list[str] = []
    if str(getattr(settings, "llm_provider", "")) != "llamacpp":
        errors.append("llm_provider_not_llamacpp")
    if len(str(getattr(settings, "llm_api_key", ""))) < 32:
        errors.append("llm_api_key_too_short")
    if not str(getattr(settings, "llm_model", "")).strip():
        errors.append("llm_model_missing")
    if not str(volume_id or getattr(settings, "runpod_network_volume_id", "")).strip():
        errors.append("network_volume_missing")
    if not str(datacenter or getattr(settings, "runpod_datacenter", "")).strip():
        errors.append("datacenter_missing")
    if int(getattr(settings, "runpod_lease_timeout", 0) or 0) < 60:
        # A lease shorter than a minute cannot survive a normal proxy cold start.
        errors.append("lease_timeout_too_short")
    if int(getattr(settings, "runpod_startup_timeout", 0) or 0) < 300:
        errors.append("startup_timeout_too_short")
    return errors
