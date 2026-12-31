"""Start the offline Estimathon Grader: python run.py."""
from __future__ import annotations

import argparse
from contextlib import closing
import os
from pathlib import Path
import socket
import sqlite3
import sys

ROOT = Path(__file__).resolve().parent


def restore_backup(source: Path, destination: Path) -> None:
    """Restore a verified SQLite snapshot to a new file, never over an event."""
    source, destination = source.resolve(), destination.resolve()
    if not source.is_file():
        raise ValueError("The backup file does not exist.")
    if destination.exists() or any(Path(str(destination) + suffix).exists() for suffix in ("-wal", "-shm")):
        raise ValueError("Choose a new --db filename. Restore never replaces an existing contest.")
    created = False
    try:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original:
            if original.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("The backup failed its database integrity check.")
            tables = {row[0] for row in original.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"metadata", "teams", "questions", "slips", "sessions", "events"}.issubset(tables):
                raise ValueError("This is not an Estimathon database backup.")
            if original.execute("PRAGMA foreign_key_check").fetchall():
                raise ValueError("The backup contains inconsistent references.")
            destination.parent.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(descriptor)
            created = True
            restored = sqlite3.connect(destination)
            try:
                original.backup(restored)
            finally:
                restored.close()
    except (sqlite3.Error, OSError) as exc:
        if created:
            destination.unlink(missing_ok=True)
        raise ValueError(f"Could not restore the backup: {exc}") from exc


def main() -> None:
    # Use the project's isolated environment even from a plain `python run.py`.
    venv_python = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if venv_python.exists() and Path(sys.prefix).resolve() != (ROOT / ".venv").resolve():
        os.execv(str(venv_python), [str(venv_python), str(Path(__file__).resolve()), *sys.argv[1:]])
    parser = argparse.ArgumentParser(description="Run the Estimathon Grader on your local Wi-Fi.")
    parser.add_argument("--host", default="0.0.0.0", help="Bind address; use 127.0.0.1 for this computer only")
    parser.add_argument("--port", default=8000, type=int)
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "contest.db")
    parser.add_argument("--demo", action="store_true", help="Load fake practice data when the contest is empty")
    parser.add_argument("--restore", type=Path, help="Restore a private backup into a NEW --db file before starting")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Port must be between 1 and 65535.")
    if args.restore:
        if args.demo:
            parser.error("Choose either --restore or --demo.")
        try:
            restore_backup(args.restore, args.db)
        except ValueError as exc:
            parser.error(str(exc))
        print(f"Backup restored into {args.db.resolve()}; the original backup was kept.", flush=True)
    try:
        import uvicorn
        from app.main import create_app
    except ImportError as exc:
        print(f"Missing dependency: {exc.name}. Install with: python -m pip install -r requirements.txt")
        raise SystemExit(1) from exc
    app = create_app(args.db.resolve())
    app.state.port = args.port
    app.state.bind_host = args.host
    if args.demo:
        try:
            app.state.seed_demo()
        except ValueError:
            # Never overwrite an existing contest to launch a demo.
            print("Existing contest kept; demo data was not loaded.")
    print("\n  ESTIMATHON GRADER\n", flush=True)
    print(f"  Open:       http://localhost:{args.port}", flush=True)
    print(f"  Projector:  http://localhost:{args.port}/scoreboard", flush=True)
    if args.host != "127.0.0.1":
        try:
            addresses = sorted({x[4][0] for x in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)})
            for address in addresses:
                if not address.startswith("127."):
                    print(f"  Wi-Fi:      http://{address}:{args.port}", flush=True)
        except OSError:
            pass
    print(f"\n  Admin code:  {app.state.admin_code}", flush=True)
    print(f"  Grader code: {app.state.grader_code}", flush=True)
    print(f"\n  Saved in: {args.db.resolve()}", flush=True)
    print("  Keep this computer awake during the contest. Ctrl+C stops the server.\n", flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
