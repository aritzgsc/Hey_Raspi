import os
import subprocess
import sys

import pytest

from heyraspi.processes import ChildJob


@pytest.mark.skipif(os.name != "nt", reason="Objeto de trabajo de Windows")
def test_closing_owned_job_stops_only_its_child():
    job = ChildJob()
    child = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(30)"])
    job.add(child)
    job.close()
    assert child.wait(timeout=3) is not None
