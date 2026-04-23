from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session
from storage.models import Base
from config.settings import settings

engine = None
SessionLocal = None


def init_db():
    global engine, SessionLocal
    db_url = f"sqlite:///{settings.database_path}"
    engine = create_engine(db_url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)


def get_session() -> Session:
    if SessionLocal is None:
        raise RuntimeError("Database not initialized. Call init_db() first.")
    return SessionLocal()
