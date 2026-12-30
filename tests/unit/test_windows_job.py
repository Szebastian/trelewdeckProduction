from __future__ import annotations

import os
import subprocess
import sys

import pytest

from dj_automix.infrastructure.audio.windows_job import KillOnCloseJob


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Objects are Windows-only")
def test_closing_job_terminates_its_child_process() -> None:
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    job = KillOnCloseJob()
    try:
        job.assign(process.pid)
        job.close()
        assert process.wait(timeout=5) is not None
    finally:
        job.close()
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
