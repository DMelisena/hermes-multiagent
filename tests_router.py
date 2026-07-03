#!/usr/bin/env python3
"""Unit tests for wa-multiagent router.pre_gateway_dispatch.

Loads router.py by file path (the plugin dir name has a hyphen so it is not a
valid module name). worker.enqueue is monkeypatched to record calls instead of
spawning subprocesses.
"""
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).parent


def _load(mod_name: str, filename: str):
    spec = importlib.util.spec_from_file_location(mod_name, HERE / filename)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


# Load worker first, then router, then point router's `worker` import at ours.
worker = _load("wa_ma_worker", "worker.py")
router = _load("wa_ma_router", "router.py")

# router does `from . import worker` lazily; intercept by injecting into sys.modules
# under the name router uses. Simpler: monkeypatch worker.enqueue and make router
# import resolve to our worker module.
sys.modules["wa-multiagent"] = type(sys)("wa-multiagent")  # placeholder package


class _Platform:
    def __init__(self, value):
        self.value = value


class _Source:
    def __init__(self, platform, user_id, chat_id):
        self.platform = platform
        self.user_id = user_id
        self.chat_id = chat_id


class _Event:
    def __init__(self, source, text):
        self.source = source
        self.text = text


# Record enqueue calls instead of spawning subprocesses.
_calls = []


def _fake_enqueue(profile, chat_id, text):
    _calls.append({"profile": profile, "chat_id": chat_id, "text": text})


# Patch the lazy `from . import worker` resolution. router does it inside the
# function via `from . import worker`. We patch by inserting a fake package.
import types
_pkg = types.ModuleType("wa_multiagent_pkg")
_pkg.worker = worker
# router.py uses `from . import worker`; emulate by patching the module's globals
# to short-circuit: replace worker.enqueue directly (router calls worker.enqueue).
worker.enqueue = _fake_enqueue
# And make `from . import worker` succeed by registering router under a package.


def _patch_router_worker():
    """Make router's `from . import worker` resolve to our worker module."""
    # Build a synthetic package 'wamapkg' containing router and worker, set
    # router.__package__ so relative import works.
    pkg = types.ModuleType("wamapkg")
    pkg.__path__ = [str(HERE)]
    sys.modules["wamapkg"] = pkg
    sys.modules["wamapkg.worker"] = worker
    sys.modules["wamapkg.router"] = router
    router.__package__ = "wamapkg"
    router.__name__ = "wamapkg.router"


_patch_router_worker()

PASS = "PASS"
FAIL = "FAIL"
results = []


def check(name, cond):
    results.append((name, cond))
    print(f"[{PASS if cond else FAIL}] {name}")


# --- Case (a): WhatsApp + known sender -> skip + enqueue once -----------------
_calls.clear()
# 6287751307448 is the 'ghina' lane in router.yaml
ev = _Event(_Source(_Platform("whatsapp"), "6287751307448", "6287751307448@s.whatsapp.net"),
            "hello there")
ret = router.pre_gateway_dispatch(ev)
ok_a = (
    isinstance(ret, dict)
    and ret.get("action") == "skip"
    and len(_calls) == 1
    and _calls[0]["profile"] == "ghina"
    and _calls[0]["chat_id"] == "6287751307448@s.whatsapp.net"
    and _calls[0]["text"] == "hello there"
)
check("(a) whatsapp known sender -> skip + enqueue(ghina) once", ok_a)
print(f"      ret={ret} calls={_calls}")

# --- Case (b): WhatsApp + unknown sender -> None, no enqueue ------------------
_calls.clear()
ev = _Event(_Source(_Platform("whatsapp"), "6280000000000", "6280000000000@s.whatsapp.net"),
            "who am i")
ret = router.pre_gateway_dispatch(ev)
ok_b = (ret is None and len(_calls) == 0)
check("(b) whatsapp unknown sender -> None, no enqueue", ok_b)
print(f"      ret={ret} calls={_calls}")

# --- Case (c): telegram platform -> None, no enqueue -------------------------
_calls.clear()
ev = _Event(_Source(_Platform("telegram"), "6287751307448", "6287751307448"),
            "hi")
ret = router.pre_gateway_dispatch(ev)
ok_c = (ret is None and len(_calls) == 0)
check("(c) telegram platform -> None, no enqueue", ok_c)
print(f"      ret={ret} calls={_calls}")

# --- Case (d): broken event -> None, does not raise --------------------------
_calls.clear()
raised = False
ret = None
try:
    ret = router.pre_gateway_dispatch(object())  # no .source -> internal error
except Exception as exc:  # must NOT happen
    raised = True
    print(f"      raised {type(exc).__name__}: {exc}")
ok_d = (ret is None and not raised and len(_calls) == 0)
check("(d) broken event -> None, does not raise", ok_d)
print(f"      ret={ret} raised={raised} calls={_calls}")

print("\n=== SUMMARY ===")
all_ok = all(c for _, c in results)
for name, cond in results:
    print(f"  {PASS if cond else FAIL}  {name}")
print(f"\nRESULT: {'ALL PASS' if all_ok else 'FAILURES PRESENT'}")
sys.exit(0 if all_ok else 1)
