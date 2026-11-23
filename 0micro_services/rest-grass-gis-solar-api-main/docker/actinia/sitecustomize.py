"""Restore the 'fork' multiprocessing start method inside the Actinia container.

Mounted into the Actinia container by docker-compose.yml and loaded by Python at
interpreter start (PYTHONPATH=/opt/actinia-patches).

Python 3.14 changed the Linux default start method from 'fork' to 'forkserver'.
actinia-core (checked up to 7.2.2) fills module-level state once at app start, e.g.
actinia_core.version.G_VERSION via init_versions(), and expects its worker processes
to inherit it. Under 'forkserver' the workers start with an empty G_VERSION, and every
project/location creation fails with HTTP 400 and the message "'version'"
(KeyError in actinia_core/processing/actinia_processing/persistent/project_management.py).
"""

import multiprocessing

try:
    multiprocessing.set_start_method("fork", force=True)
except (RuntimeError, ValueError):
    pass
