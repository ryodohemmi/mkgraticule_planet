"""Offline smoke test. Run using the installed package from outside its source tree."""
import hashlib
from importlib import resources
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def offline(event, args):
    if event in ("socket.connect", "socket.getaddrinfo"):
        raise AssertionError(f"Unexpected network call: {event}")


def check():
    from mkgraticule_planet import get_body_radii, mkgraticule
    root = resources.files("mkgraticule_planet").joinpath("data")
    manifest = json.loads(root.joinpath("manifest.json").read_text())
    for row in manifest["files"]:
        raw = root.joinpath(*row["path"].split("/")).read_bytes()
        assert len(raw) == row["size"] and hashlib.sha256(raw).hexdigest() == row["sha256"]
    assert get_body_radii("PHOBOS", kernel_generic=True) == (13,11.4,9.1)
    result = mkgraticule(Path("phobos.ply"), kernel_generic=True, body=401, grid=(30,30), res=(5,5))
    assert result.output_path.is_file() and result.vertex_count > 0 and result.ray_engine is None
    assert "spiceypy" not in sys.modules
    subprocess.run([sys.executable, "-m", "mkgraticule_planet", "-kgen", "--body", "PHOBOS", "--kernel-info"], check=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        os.environ["PROJ_NETWORK"] = "OFF"
        cwd = os.getcwd()
        try:
            os.chdir(temp)
            sys.addaudithook(offline)
            check()
        finally:
            os.chdir(cwd)
