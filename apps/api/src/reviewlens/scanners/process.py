from __future__ import annotations

import asyncio
import os
import signal
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class CommandResult:
    returncode: int
    stdout: bytes
    stderr: bytes
    timed_out: bool
    elapsed_ms: int
    output_truncated: bool = False


async def _read_bounded(stream: asyncio.StreamReader, limit: int) -> tuple[bytes, bool]:
    chunks: list[bytes] = []
    total = 0
    truncated = False
    while True:
        chunk = await stream.read(65536)
        if not chunk:
            break
        if total + len(chunk) > limit:
            remaining = max(0, limit - total)
            if remaining:
                chunks.append(chunk[:remaining])
                total += remaining
            truncated = True
            # Drain remaining bytes without storing them to avoid blocking the child.
            while await stream.read(65536):
                pass
            break
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks), truncated


def trusted_environment(scratch: Path) -> dict[str, str]:
    """Minimal environment for scanner subprocesses; never inherits app secrets."""
    scratch.mkdir(parents=True, exist_ok=True, mode=0o700)
    return {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(scratch),
        "TMPDIR": str(scratch),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "SEMGREP_SEND_METRICS": "off",
        "NO_COLOR": "1",
        "CI": "1",
    }


async def run_command(
    argv: list[str],
    *,
    cwd: Path,
    timeout_seconds: float,
    max_output_bytes: int,
    env: dict[str, str] | None = None,
) -> CommandResult:
    started = time.perf_counter()
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(cwd),
        env=env or trusted_environment(cwd),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )

    async def communicate() -> tuple[bytes, bytes, bool]:
        assert process.stdout is not None
        assert process.stderr is not None
        stdout_task = asyncio.create_task(_read_bounded(process.stdout, max_output_bytes))
        stderr_task = asyncio.create_task(_read_bounded(process.stderr, max_output_bytes))
        try:
            (stdout, out_trunc), (stderr, err_trunc) = await asyncio.gather(
                stdout_task, stderr_task
            )
            return stdout, stderr, out_trunc or err_trunc
        except asyncio.CancelledError:
            stdout_task.cancel()
            stderr_task.cancel()
            raise

    timed_out = False
    try:
        stdout, stderr, truncated = await asyncio.wait_for(
            communicate(), timeout=timeout_seconds
        )
        returncode = await process.wait()
    except TimeoutError:
        timed_out = True
        await _kill_process_group(process)
        await process.wait()
        stdout = b""
        stderr = b""
        truncated = False
        returncode = 124

    elapsed = int((time.perf_counter() - started) * 1000)
    return CommandResult(
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
        timed_out=timed_out,
        elapsed_ms=elapsed,
        output_truncated=truncated,
    )


async def _kill_process_group(process: asyncio.subprocess.Process) -> None:
    if process.returncode is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        try:
            process.kill()
        except ProcessLookupError:
            pass
