"""Start the PDF converter as a separate process, and stop it if it takes too long."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from jiaoduan.core.errors import NOT_ACTIONABLE as LOAD_FAILED
from jiaoduan.core.errors import LayerError as TenghuangError

ORIGINAL = "original.pdf"
TIMEOUT = 90.0


async def convert_pdf(path: Path, timeout: float = TIMEOUT) -> dict[str, Any]:
    """What ``jiaoduan.reading.pdf.convert`` makes of the file at ``path``.

    ``-I`` keeps the current directory and the environment out of the converter's imports: the
    daemon may have been started from anywhere.
    """
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-I", "-m", "jiaoduan.reading.pdf.convert", str(path),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout)
    except TimeoutError:
        raise TenghuangError(
            LOAD_FAILED, f"reading the PDF took more than {timeout:g}s and was stopped"
        ) from None
    finally:
        # Also when the caller gives up (a crawl that is stopped): no converter is left behind.
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode != 0:
        said = err.decode("utf-8", "replace").strip().splitlines()
        raise TenghuangError(
            LOAD_FAILED, "the PDF could not be read: " + (said[-1] if said else "no reason given")
        )
    try:
        result = json.loads(out)
    except json.JSONDecodeError as exc:
        raise TenghuangError(
            LOAD_FAILED, f"the PDF converter answered with nonsense: {exc}"
        ) from exc
    if not isinstance(result, dict):
        raise TenghuangError(LOAD_FAILED, "the PDF converter answered with nonsense")
    if result.get("error"):
        raise TenghuangError(LOAD_FAILED, f"the PDF could not be read: {result['error']}")
    return result
