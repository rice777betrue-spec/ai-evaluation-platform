import os
from pathlib import Path
from sqlalchemy import URL, create_engine, event
from sqlalchemy.orm import sessionmaker


def db_url():
    path = (
        os.environ.get("AI_EVAL_DB")
        or Path(__file__).resolve().parents[3] / "platform.sqlite"
    )
    return URL.create("sqlite", database=str(Path(path).resolve()))


def build_engine():
    engine = create_engine(
        db_url(), connect_args={"check_same_thread": False, "timeout": 10}
    )

    @event.listens_for(engine, "connect")
    def constraints(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")

    return engine


engine = build_engine()
Session = sessionmaker(engine, expire_on_commit=False)


def session():
    with Session() as db:
        yield db
