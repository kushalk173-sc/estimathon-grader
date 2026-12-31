"""Run one grading server against Railway's persistent contest volume."""
from __future__ import annotations

import os
from pathlib import Path
import re
import tempfile
from typing import Mapping

import uvicorn


VOLUME_PATH = Path("/data")
_CODE_PATTERN = re.compile(r"[A-Za-z0-9_-]{24,100}\Z")


def configuration(environ: Mapping[str, str]) -> tuple[Path, int, bool]:
    """Validate cloud settings before opening or creating any contest database."""
    mount = environ.get("RAILWAY_VOLUME_MOUNT_PATH", "")
    database = environ.get("ESTIMATHON_DB", "")
    if not mount or Path(mount).resolve() != VOLUME_PATH.resolve():
        raise RuntimeError("Attach a persistent Railway volume at /data before starting.")
    db_path = VOLUME_PATH / "contest.db"
    if not database or Path(database).resolve() != db_path.resolve():
        raise RuntimeError("Set ESTIMATHON_DB=/data/contest.db before starting.")
    if db_path.resolve().parent != VOLUME_PATH.resolve():
        raise RuntimeError("The contest database must stay inside the persistent volume.")
    if not VOLUME_PATH.is_dir():
        raise RuntimeError("The persistent volume is unavailable.")
    try:
        port = int(environ.get("PORT", ""))
    except ValueError:
        raise RuntimeError("PORT must be an integer from 1 to 65535.") from None
    if not 1 <= port <= 65535:
        raise RuntimeError("PORT must be an integer from 1 to 65535.")
    admin = environ.get("ESTIMATHON_ADMIN_CODE", "")
    grader = environ.get("ESTIMATHON_GRADER_CODE", "")
    if not _CODE_PATTERN.fullmatch(admin) or not _CODE_PATTERN.fullmatch(grader) or admin == grader:
        raise RuntimeError("Set distinct admin and grader codes of 24–100 URL-safe characters.")
    seed = environ.get("ESTIMATHON_SEED_DEMO", "0")
    if seed not in {"0", "1"}:
        raise RuntimeError("ESTIMATHON_SEED_DEMO must be 0 or 1.")
    # The database and its backups must use the mounted volume, never the image.
    try:
        with tempfile.TemporaryFile(dir=VOLUME_PATH) as probe:
            probe.write(b"storage-check")
            probe.flush()
            os.fsync(probe.fileno())
    except OSError:
        raise RuntimeError("The persistent volume is not writable.") from None
    return db_path, port, seed == "1"


def build_app():
    db_path, port, seed_requested = configuration(os.environ)
    database_existed = db_path.exists()
    from app.main import create_app

    app = create_app(db_path)
    app.state.port = port
    # Only a newly created database may be seeded. Keeping the switch enabled
    # must not recreate practice data after the organizer resets the contest.
    if seed_requested and not database_existed:
        app.state.seed_demo()
    return app, port


def main() -> None:
    os.umask(0o077)
    app, port = build_app()
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=port,
        workers=1,
        proxy_headers=False,
        timeout_graceful_shutdown=20,
        access_log=False,
    )


if __name__ == "__main__":
    main()
