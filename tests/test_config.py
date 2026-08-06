"""Offline regression guards for the model/gateway configuration (v2.1.3).

Would have caught, historically:
  - max_tokens=16000 on leader/worker, above deepseek-v4's 8192 output cap
    (the gateway rejected every plan/build call)
  - webapp gateway timeout_s lower than the gateway's per-model timeouts
    (the client cut working calls at 120s with ReadTimeout)
  - a retry_policy using a nested per-exception schema that the running
    LiteLLM version silently ignores (fields are `<Exception>Retries`)

No network, no gateway required. Run: python -m tests.test_config
"""

from pathlib import Path
import os
import sys
import tempfile

_TMP = tempfile.mkdtemp(prefix="loop_config_test_")
os.environ["LOOP_HOME"] = _TMP
# HARD-set (not setdefault): loopeng.config binds CONFIG_DIR at import time,
# so the test must own the value — a shell-exported LOOP_CONFIG_DIR would
# make the test validate a DIFFERENT config tree than the repo's.
os.environ["LOOP_CONFIG_DIR"] = str(Path(__file__).resolve().parent.parent / "config")

import yaml  # noqa: E402

from loopeng.agents.leader import Leader  # noqa: E402
from loopeng.agents.worker import Worker  # noqa: E402
from loopeng.config import load  # noqa: E402

FAILURES: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"  [{'OK' if cond else 'FAIL'}]   {name}" + (f"  ({detail})" if detail else ""))
    if not cond:
        FAILURES.append(name)


class _DummyGateway:
    """Minimal stand-in: the agents only store it; no calls are made."""


def main() -> None:
    print("CONFIG REGRESSION GUARDS (offline)")
    print("-" * 60)

    # 1. Agent max_tokens must fit deepseek-v4's 8192 output cap.
    for cls, args in ((Leader, ("m", 3)), (Worker, ("m",))):
        agent = cls(_DummyGateway(), *args)
        check(f"{cls.__name__} max_tokens <= 8192",
              agent._max_tokens <= 8192, f"{agent._max_tokens}")

    # 2. Timeout hierarchy: every gateway per-model timeout and the global
    #    request_timeout must fit inside the webapp's client timeout_s, or
    #    the client cuts working calls (the 120-vs-300 incident).
    cfg = load()
    # Resolve litellm.yaml from the SAME config dir the app loaded — never a
    # hardcoded twin, so the two files can't drift apart under the test.
    litellm = yaml.safe_load(
        (Path(os.environ["LOOP_CONFIG_DIR"]) / "litellm.yaml").read_text())
    for entry in litellm["model_list"]:
        lp = entry.get("litellm_params", {})
        if "timeout" in lp:
            check(f"model '{entry['model_name']}' timeout <= client timeout_s",
                  lp["timeout"] <= cfg.gateway.timeout_s,
                  f"{lp['timeout']} <= {cfg.gateway.timeout_s}")
    check("global request_timeout <= client timeout_s",
          litellm["litellm_settings"]["request_timeout"] <= cfg.gateway.timeout_s,
          f"{litellm['litellm_settings']['request_timeout']} <= {cfg.gateway.timeout_s}")

    # 3. retry_policy must use the flat `<Exception>Retries` schema this
    #    LiteLLM version understands (a nested map is silently ignored).
    rp = litellm["router_settings"]["retry_policy"]
    bad = [k for k in rp if not k.endswith("Retries")]
    check("retry_policy keys are <Exception>Retries style", not bad, str(bad) or "all ok")

    # 4. Default-stack fallbacks must not repeat the identical upstream
    #    (a same-model alias as first fallback burns a full timeout cycle).
    fb = {f["deepseek-v4-pro"][0] for f in litellm["router_settings"]["fallbacks"]
          if "deepseek-v4-pro" in f}
    check("deepseek-v4-pro first fallback differs from primary",
          "assistant-leader" not in fb, str(fb))

    print()
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}):")
        for f in FAILURES:
            print(f"  - {f}")
        sys.exit(1)
    print("ALL CONFIG REGRESSION GUARDS PASSED")


if __name__ == "__main__":
    main()
