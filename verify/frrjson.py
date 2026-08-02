"""Run FRR show commands inside containerlab nodes and return parsed JSON.

Everything in this project asserts on structured output rather than
screen-scraped text. FRR emits JSON for every show command the lab cares about,
and those field names stay stable across releases in a way that column layouts
do not.

One environment note that shapes this module: the FRR image ships no
/etc/frr/vtysh.conf, and without it every vtysh invocation writes two warnings
to stderr. The lab ships that file per node, so stderr stays empty and any
stderr output here is a genuine error worth surfacing.
"""

from __future__ import annotations

import json
import subprocess

DEFAULT_LAB = "routing-lab"
DEFAULT_TIMEOUT = 15

# Substrings docker uses when the container simply is not there. These mean
# "the lab is not deployed", which is a different failure from "a check failed".
_MISSING_MARKERS = (
    "no such container",
    "no such object",
    "is not running",
    "cannot connect to the docker daemon",
)


class LabNotReady(RuntimeError):
    """The lab is not deployed, or one of its containers is missing.

    verify.py maps this to exit code 2 rather than 1: CI needs to tell
    "the topology never came up" apart from "the topology came up wrong".
    """


class FrrCommandError(RuntimeError):
    """The command reached FRR but did not succeed."""


def container_name(node: str, lab: str = DEFAULT_LAB) -> str:
    """containerlab names runtime containers clab-<lab>-<node>."""
    return f"clab-{lab}-{node}"


def _docker_exec(node, argv, lab=DEFAULT_LAB, timeout=DEFAULT_TIMEOUT):
    cmd = ["docker", "exec", container_name(node, lab)] + argv
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:  # docker itself is absent
        raise LabNotReady(f"docker not found on PATH: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise FrrCommandError(f"{node}: {' '.join(argv)} timed out after {timeout}s") from exc


def show(node: str, command: str, lab: str = DEFAULT_LAB, timeout: int = DEFAULT_TIMEOUT) -> dict:
    """Return the parsed JSON of `<command> json` run on `node`.

    Raises LabNotReady if the container is missing, FrrCommandError otherwise.
    """
    out = _docker_exec(node, ["vtysh", "-c", f"{command} json"], lab, timeout)

    if out.returncode != 0:
        err = (out.stderr or "").strip()
        if any(m in err.lower() for m in _MISSING_MARKERS):
            raise LabNotReady(f"{container_name(node, lab)}: {err}")
        raise FrrCommandError(f"{node}: {command}: {err}")

    body = out.stdout.strip()
    if not body:
        # A command that produces nothing is not valid JSON but is often just
        # an empty table; treat it as an empty result rather than an error.
        return {}
    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise FrrCommandError(f"{node}: {command}: output was not JSON: {body[:200]}") from exc


def ping(node: str, dest: str, source: str | None = None, count: int = 3,
         wait: int = 2, lab: str = DEFAULT_LAB) -> tuple[bool, str]:
    """Ping from inside a node. Returns (succeeded, one-line summary)."""
    argv = ["ping", "-c", str(count), "-W", str(wait)]
    if source:
        argv += ["-I", source]
    argv.append(dest)

    out = _docker_exec(node, argv, lab, timeout=count * wait + 10)
    if out.returncode != 0 and any(m in (out.stderr or "").lower() for m in _MISSING_MARKERS):
        raise LabNotReady(f"{container_name(node, lab)}: {out.stderr.strip()}")

    summary = ""
    for line in (out.stdout or "").splitlines():
        if "packet loss" in line:
            summary = line.strip()
            break
    if not summary:
        summary = (out.stderr or out.stdout or "no output").strip().splitlines()[-1:] or [""]
        summary = summary[0]
    return out.returncode == 0, summary


def require_nodes(nodes, lab: str = DEFAULT_LAB) -> None:
    """Fail fast with LabNotReady if any expected container is absent.

    Called once before the polling loop so that "lab not deployed" is reported
    immediately instead of after the full --wait timeout expires.
    """
    try:
        listing = subprocess.run(
            ["docker", "ps", "--format", "{{.Names}}"],
            capture_output=True, text=True, timeout=DEFAULT_TIMEOUT,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        raise LabNotReady(f"cannot query docker: {exc}") from exc

    if listing.returncode != 0:
        raise LabNotReady(f"cannot query docker: {(listing.stderr or '').strip()}")

    running = set(listing.stdout.split())
    missing = [container_name(n, lab) for n in nodes if container_name(n, lab) not in running]
    if missing:
        raise LabNotReady(
            "not running: " + ", ".join(missing)
            + f"\nDeploy first:  sudo containerlab deploy -t {lab}.clab.yml"
        )
