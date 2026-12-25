import os
import subprocess
import sys


def test_importing_the_package_turns_off_onnxruntime_telemetry():
    env = {k: v for k, v in os.environ.items() if k != "ORT_DISABLE_TELEMETRY"}
    run = lambda env: subprocess.run(  # noqa: E731
        [sys.executable, "-c", "import kiasume, os; print(os.environ['ORT_DISABLE_TELEMETRY'])"],
        env=env, capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()
    assert run(env) == "1"
    assert run({**env, "ORT_DISABLE_TELEMETRY": "0"}) == "0"  # your own setting wins
