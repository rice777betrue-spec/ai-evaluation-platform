"""Create a consistent SQLite backup, or restore a backup to a NEW database path."""
import argparse
import os
import sqlite3
from contextlib import closing
from pathlib import Path


def copy_verified(source: Path, destination: Path):
    source = source.resolve(strict=True)
    # Refuse existing files (including a running database); use read-only source.
    if any(Path(str(destination)+suffix).exists() for suffix in ('-wal','-shm','-journal')):
        raise FileExistsError('Destination has SQLite sidecars; choose a fresh path')
    fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    try:
        with closing(sqlite3.connect(source.as_uri()+'?mode=ro', uri=True)) as src, closing(sqlite3.connect(destination)) as dst:
            src.backup(dst)
            if dst.execute('pragma integrity_check').fetchall()!=[('ok',)] or dst.execute('pragma foreign_key_check').fetchone():
                raise ValueError('Backup integrity check failed')
            return dst.execute('select version_num from alembic_version').fetchone()[0]
    except BaseException:
        destination.unlink(missing_ok=True);raise

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('source',type=Path);p.add_argument('destination',type=Path)
    args=p.parse_args();print('Verified schema revision:',copy_verified(args.source,args.destination))
