#!/usr/bin/env python
"""Prove the gateway would actually START the hermeslink platform — without restarting it.

The bug this guards against: `hermes plugins enable` reports success, yet the platform
never starts and nothing logs why. `gateway/config_env._enable_plugin_platform` gates
env-only platforms on ``entry.is_connected(...)`` and seeds extras from
``entry.env_enablement_fn()``, which MUST return a dict (a bool is silently discarded).
``is_connected`` must mean *configured* (``validate_config``), not "socket is up".

This probe runs the real registration callables and the real gate function. It does not
run the plugin loader, so a green result means "the gate passes", and the adapter still
only starts on the next gateway restart.

    cd ~/.hermes/hermes-agent && ./venv/bin/python \
        ~/hermes_space/hermeslink/plugin/tests/enablement_probe.py
"""

import os
import sys

os.environ.setdefault("HERMES_HOME", "/home/user/.hermes")
sys.path.insert(0, "/home/user/.hermes/hermes-agent")
sys.path.insert(0, "/home/user/hermes_space/hermeslink/plugin")
if os.environ.get("HERMESLINK_PLUGIN_DIR"):
    sys.path.insert(0, os.environ["HERMESLINK_PLUGIN_DIR"])

from gateway.config import Platform, load_gateway_config  # noqa: E402
from gateway.config_env import _enable_plugin_platform, _plugin_probe_seed  # noqa: E402
from gateway.platform_registry import PlatformEntry, platform_registry  # noqa: E402

from hermeslink import adapter as hl  # noqa: E402


class CaptureCtx:
    """Stands in for PluginContext: records exactly what register() passes."""

    def __init__(self):
        self.kwargs = {}

    def register_platform(self, **kwargs):
        self.kwargs = kwargs


def main() -> int:
    ctx = CaptureCtx()
    hl.register(ctx)
    kwargs = dict(ctx.kwargs)
    name = kwargs.pop("name")
    label = kwargs.pop("label")
    factory = kwargs.pop("adapter_factory")
    check_fn = kwargs.pop("check_fn")
    validate = kwargs.pop("validate_config", None)

    entry = PlatformEntry(
        name=name, label=label, adapter_factory=factory, check_fn=check_fn,
        validate_config=validate, source="plugin", plugin_name="hermeslink-platform",
        **kwargs,
    )
    platform_registry.register(entry)

    print(f"registered entry: {entry.name}")
    print(f"  validate_config returns bool : {type(entry.validate_config(None)) is bool}")
    print(f"  is_connected(None)           : {entry.is_connected(None)}")
    seed = _plugin_probe_seed(entry)
    print(f"  env_enablement_fn seed       : "
          f"{sorted(seed) if isinstance(seed, dict) else repr(seed)}")
    print(f"  check_fn (aiohttp present)   : {entry.check_fn()}")

    config = load_gateway_config()
    _enable_plugin_platform(config, entry)

    cfg = config.platforms.get(Platform(name))
    enabled = bool(cfg and cfg.enabled)
    extra = (cfg.extra or {}) if cfg else {}
    print(f"  gateway cfg enabled          : {enabled}")
    print(f"  extra keys seeded            : {sorted(extra)}")
    print(f"  has server / token           : {bool(extra.get('server'))} / {bool(extra.get('token'))}")

    if not (enabled and extra.get("server") and extra.get("token")):
        print("❌ the gateway would SKIP hermeslink at startup")
        return 1
    print("✅ the gateway would start the hermeslink adapter on its next restart")
    return 0


if __name__ == "__main__":
    sys.exit(main())
