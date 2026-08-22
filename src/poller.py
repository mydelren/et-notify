"""Collect peers via easytier-cli. Failure returns None (state machine must not advance)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import Optional

from state import PeerSnapshot

DEFAULT_RPC = "127.0.0.1:15888"
TIMEOUT_SEC = 10


def cli_path() -> str:
    return os.environ.get("ET_CLI") or shutil.which("easytier-cli") or "/usr/local/bin/easytier-cli"


def rpc_addr() -> str:
    return os.environ.get("ET_RPC_ADDR") or DEFAULT_RPC


def fetch_peers(rpc: str | None = None, timeout: int = TIMEOUT_SEC) -> Optional[list[PeerSnapshot]]:
    addr = rpc or rpc_addr()
    cmd = [cli_path(), "-o", "json", "-p", addr, "peer", "list"]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, list):
        return None
    peers: list[PeerSnapshot] = []
    for row in data:
        if isinstance(row, dict):
            peers.append(PeerSnapshot.from_dict(row))
    return peers
