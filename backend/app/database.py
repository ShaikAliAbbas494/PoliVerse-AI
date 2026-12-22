from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker
from dotenv import load_dotenv
import os

# Load .env
load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

# SQL statement logging is OFF by default. Set SQL_ECHO=true in
# backend/.env to log statements while debugging. Bound parameter
# values (comment text, etc.) are never logged or included in
# database error messages (hide_parameters=True).
SQL_ECHO = os.getenv("SQL_ECHO", "false").strip().lower() in (
    "1", "true", "yes", "on"
)

engine = create_engine(
    DATABASE_URL,
    echo=SQL_ECHO,
    hide_parameters=True
)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine
)

Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()