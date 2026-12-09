"""Binary protocol for the optional standalone Rust ray intersector."""
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

import numpy as np


_RUST_PROBE_TIMEOUT = 30


def bundled_rust_binary():
    name = "mkgraticule-ray.exe" if sys.platform == "win32" else "mkgraticule-ray"
    return Path(sys.prefix) / "libexec" / "mkgraticule-planet" / "bin" / name


def probe_rust_backend(binary):
    try:
        version = subprocess.check_output(
            [binary, "--version"], text=True, errors="replace", stderr=subprocess.PIPE, timeout=_RUST_PROBE_TIMEOUT
        ).split()
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Rust backend at {binary} did not respond to --version within {exc.timeout:g} seconds") from exc
    except OSError as exc:
        raise RuntimeError(f"Unable to run Rust backend at {binary}: {exc}") from exc
    except subprocess.CalledProcessError as exc:
        reason = exc.stderr.strip() or f"exit status {exc.returncode}"
        raise RuntimeError(f"Unable to query Rust backend at {binary}: {reason}") from exc
    if len(version) != 3 or version[0] != "mkgraticule-ray" or version[2] != "MKGRAY01":
        raise RuntimeError(f"Incompatible mkgraticule-ray protocol at {binary} (expected MKGRAY01)")
    return binary, version[1]


def _find_rust_backend():
    bundled = bundled_rust_binary()
    binary = bundled if bundled.is_file() else shutil.which("mkgraticule-ray")
    if not binary:
        raise RuntimeError(
            "--ray-engine rust requires the optional Rust backend. "
            "Its executable (mkgraticule-ray) was not found on PATH.\n"
            "For a Conda build with the Rust backend included, see the installation guide at "
            "https://mkgraticule-planet.readthedocs.io/en/latest/installation/#experimental-rust-engine-v20\n"
            "For a source build, run 'cargo install --locked --offline --path rust' "
            "from the source checkout and add Cargo's binary directory to PATH.\n"
            "You can also retry with --ray-engine auto."
        )
    return probe_rust_backend(binary)


def rust_points(mesh, directions, origin, far, offset, batch, *, backend=None):
    binary, version = _find_rust_backend() if backend is None else backend
    with tempfile.TemporaryDirectory(prefix="mkgraticule-rays-") as temp:
        request, response = (Path(temp) / name for name in ("input", "hits"))
        with request.open("wb") as stream:
            stream.write(struct.pack("<8sQQQ", b"MKGRAY01", len(mesh.faces), len(directions), batch))
            for first in range(0, len(mesh.faces), 65536):
                np.asarray(mesh.vertices[mesh.faces[first:first + 65536]], dtype="<f8").tofile(stream)
            for first in range(0, len(directions), batch):
                d = directions[first:first + batch]
                np.column_stack((origin + far * d, -d)).astype("<f8", copy=False).tofile(stream)
        try:
            subprocess.run(
                [binary, request, response], check=True, capture_output=True, encoding="utf-8", errors="replace"
            )
        except OSError as exc:
            raise RuntimeError(f"Unable to run Rust backend at {binary}: {exc}") from exc
        except subprocess.CalledProcessError as exc:
            reason = exc.stderr.strip() or f"exit status {exc.returncode}"
            raise RuntimeError(f"Rust backend at {binary} failed: {reason}") from exc
        with response.open("rb") as stream:
            header = stream.read(16)
            if len(header) != 16:
                raise RuntimeError("Incomplete mkgraticule-ray response")
            magic, threads = struct.unpack("<8sQ", header)
            faces = np.fromfile(stream, dtype="<i8")
        if magic != b"MKGRAY01" or len(faces) != len(directions) or np.any((faces < -1) | (faces >= len(mesh.faces))):
            raise RuntimeError("Invalid response from mkgraticule-ray")
    # Reconstruct locations with the same plane convention as the mesh
    # intersectors. Tiny differences at coincident polar samples otherwise
    # rotate the tube frames even when serialized edge coordinates agree.
    from trimesh.intersections import planes_lines
    from trimesh.util import unitize

    points = np.full(directions.shape, np.nan)
    hit = faces >= 0
    for first in range(0, len(faces), batch):
        indices = np.flatnonzero(hit[first:first + batch]) + first
        if len(indices) == 0:
            continue
        triangles = faces[indices]
        d = directions[indices]
        locations, valid = planes_lines(mesh.vertices[mesh.faces[triangles, 0]], mesh.face_normals[triangles],
                                        origin + far * d, unitize(-d))
        points[indices[valid]] = locations + offset * d[valid]
        hit[indices[~valid]] = False
    return points, hit, {"backend_version": version, "rust_threads": threads}
