"""Standalone background worker: ``python -m app.worker``.

Use this when the web service runs with EMBEDDED_WORKER=false (e.g. docker-compose or a paid Render
background worker). Multiple workers can run concurrently; jobs are claimed with SKIP LOCKED.
"""

from __future__ import annotations

import logging
import signal
import threading

from app.config import get_settings
from app.services.jobs import Worker


def main() -> None:
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    worker = Worker(mode="standalone")
    stop = threading.Event()

    def _shutdown(*_: object) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    worker.start()
    stop.wait()
    worker.stop(timeout=30)


if __name__ == "__main__":
    main()
