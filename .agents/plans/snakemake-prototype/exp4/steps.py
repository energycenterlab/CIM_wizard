"""Stand-in for cim_wizard_2's step runner: the same function runs in the warm pool and in a plain local run."""
import json, os, time


def run(spec):
    params = spec.get("params") or {}
    if params.get("fail") and params["fail"] == spec["wildcards"].get("chunk"):
        raise RuntimeError("step failed")
    time.sleep(float(params.get("work_s", 0.5)))  # the real work: vectorised pandas/shapely on one chunk
    for out in spec["output"]:
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w") as f:
            json.dump({"rule": spec["rule"], "wildcards": spec["wildcards"], "pid": os.getpid()}, f)
