# Its tables are made when it starts, as the first pages of SQLAlchemy's documentation do it.
printf 'fastapi[standard]\nsqlalchemy\npsycopg[binary]\n' | put requirements.txt
put main.py <<'P'
import os

from fastapi import FastAPI
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


class Base(DeclarativeBase):
    pass


class Note(Base):
    __tablename__ = "notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    text: Mapped[str]


engine = create_engine(os.environ["DATABASE_URL"].replace("postgres://", "postgresql+psycopg://"))
Base.metadata.create_all(engine)
app = FastAPI()


@app.get("/")
def home():
    with Session(engine) as session:
        session.add(Note(text="one"))
        session.commit()
        return {"notes": session.scalar(select(func.count()).select_from(Note)) > 0}
P
text='"notes":true'
