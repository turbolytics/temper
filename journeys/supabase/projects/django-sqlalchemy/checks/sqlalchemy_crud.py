"""SQLAlchemy 2.x with Psycopg 3: create the table (create), or create, read, update and delete one note and
repeat a query eight times (Psycopg prepares a statement after five) (crud). POOLER_SETTINGS=on passes
prepare_threshold=None through connect_args, the Psycopg setting Supabase's "Disabling prepared statements"
gives (https://supabase.com/docs/guides/troubleshooting/disabling-prepared-statements-qL8lEL).
Writes $TEMPER_OBSERVED/sqlalchemy-create.json or sqlalchemy-crud-<path>.json.
    python checks/sqlalchemy_crud.py create|crud <path>
"""
import json
import os
import sys

from sqlalchemy import String, create_engine, func, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


class Base(DeclarativeBase):
    pass


class Memo(Base):
    __tablename__ = "memos"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str]


action, path = sys.argv[1], sys.argv[2]
url = os.environ["DATABASE_URL"].replace("postgres://", "postgresql+psycopg://", 1)
connect_args = {"prepare_threshold": None} if os.environ.get("POOLER_SETTINGS") == "on" else {}
engine = create_engine(url, connect_args=connect_args)
seen = {}
try:
    if action == "create":
        Base.metadata.create_all(engine)
        seen["created"] = True
    else:
        with Session(engine) as s:
            memo = Memo(title=f"Ada {path}", body="first")
            s.add(memo)
            s.commit()
            seen["create"] = {"title": memo.title, "body": memo.body}
            found = s.get(Memo, memo.id)
            seen["read"] = {"title": found.title, "body": found.body}
            found.body = "second"
            s.commit()
            seen["update"] = {"body": s.scalar(select(Memo.body).where(Memo.id == memo.id))}
            seen["repeated"] = []
            for _ in range(8):
                seen["repeated"].append(s.scalar(select(func.count()).select_from(Memo).where(Memo.id == memo.id)))
                s.commit()
            s.delete(s.get(Memo, memo.id))
            s.commit()
            seen["after_delete"] = s.scalar(select(func.count()).select_from(Memo).where(Memo.id == memo.id))
except Exception as e:  # noqa: BLE001 - the part's result is the error, recorded
    seen["error"] = f"{type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}"
finally:
    engine.dispose()
part = "sqlalchemy-create" if action == "create" else f"sqlalchemy-crud-{path}"
with open(os.path.join(os.environ["TEMPER_OBSERVED"], f"{part}.json"), "w") as fh:
    json.dump(seen, fh, indent=1)
