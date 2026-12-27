from contextlib import asynccontextmanager
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sqlite3
import time

from fastapi import Depends, FastAPI, HTTPException, Path as PathParam, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "my_app.db"

LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"
console_handler = logging.StreamHandler()
console_handler.setLevel(logging.INFO)

file_handler = RotatingFileHandler(
    BASE_DIR / "api.log",
    maxBytes=1_000_000,
    backupCount=3,
    encoding="utf-8",
)
file_handler.setLevel(logging.INFO)

logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, handlers=[console_handler, file_handler])
log = logging.getLogger("grades_api")


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db():
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    conn = get_connection()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS subjects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS grades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL REFERENCES students(id),
                subject_id INTEGER NOT NULL REFERENCES subjects(id),
                score INTEGER NOT NULL,
                comment TEXT DEFAULT ''
            );
            """
        )
        if conn.execute("SELECT COUNT(*) AS cnt FROM students").fetchone()["cnt"] == 0:
            conn.executemany(
                "INSERT INTO students (full_name) VALUES (?)",
                [("Олена Коваль",), ("Максим Бондар",), ("Ірина Ткаченко",)],
            )
        if conn.execute("SELECT COUNT(*) AS cnt FROM subjects").fetchone()["cnt"] == 0:
            conn.executemany(
                "INSERT INTO subjects (title) VALUES (?)",
                [("Фізика",), ("SQL та бази даних",), ("Python",)],
            )
        conn.commit()
        log.info("Базу %s готово до роботи", DB_PATH.name)
    except Exception:
        log.exception("Помилка ініціалізації БД")
        raise
    finally:
        conn.close()
    yield
    log.info("Сервер зупиняється")


app = FastAPI(title="Grades API", version="1.0", lifespan=lifespan)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    ms = (time.perf_counter() - start) * 1000
    log.info("%s %s -> %s (%.1f ms)", request.method, request.url.path, response.status_code, ms)
    return response


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception):
    log.exception("Непередбачена помилка під час %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Внутрішня помилка сервера"})


class GradeCreate(BaseModel):
    student_id: int = Field(ge=1)
    subject_id: int = Field(ge=1)
    score: int = Field(ge=1, le=100)
    comment: str = Field(default="", max_length=300)


class GradePatch(BaseModel):
    score: int | None = Field(default=None, ge=1, le=100)
    comment: str | None = Field(default=None, max_length=300)


class GradeOut(BaseModel):
    id: int
    student_id: int
    subject_id: int
    student_name: str
    subject_title: str
    score: int
    comment: str


def fetch_grade_or_404(grade_id: int, db: sqlite3.Connection) -> sqlite3.Row:
    row = db.execute(
        """
        SELECT g.id, g.student_id, g.subject_id, s.full_name AS student_name,
               sub.title AS subject_title, g.score, g.comment
        FROM grades g
        JOIN students s ON s.id = g.student_id
        JOIN subjects sub ON sub.id = g.subject_id
        WHERE g.id = ?
        """,
        (grade_id,),
    ).fetchone()
    if row is None:
        log.warning("Оцінку з id=%s не знайдено", grade_id)
        raise HTTPException(status_code=404, detail="Оцінку не знайдено")
    return row


@app.get("/api/meta", tags=["meta"], summary="Довідники студентів і предметів")
def get_meta(db: sqlite3.Connection = Depends(get_db)):
    students = [dict(r) for r in db.execute("SELECT id, full_name FROM students ORDER BY id").fetchall()]
    subjects = [dict(r) for r in db.execute("SELECT id, title FROM subjects ORDER BY id").fetchall()]
    return {"students": students, "subjects": subjects}


@app.get("/api/items", tags=["grades"], summary="Список оцінок")
def list_grades(
    student_id: int | None = Query(default=None, ge=1),
    db: sqlite3.Connection = Depends(get_db),
) -> list[GradeOut]:
    sql = """
        SELECT g.id, g.student_id, g.subject_id, s.full_name AS student_name,
               sub.title AS subject_title, g.score, g.comment
        FROM grades g
        JOIN students s ON s.id = g.student_id
        JOIN subjects sub ON sub.id = g.subject_id
    """
    params: list[object] = []
    if student_id is not None:
        sql += " WHERE g.student_id = ?"
        params.append(student_id)
    sql += " ORDER BY g.id"
    rows = db.execute(sql, params).fetchall()
    return [GradeOut(**dict(r)) for r in rows]


@app.get("/api/items/{grade_id}", tags=["grades"], summary="Одна оцінка")
def get_grade(grade_id: int = PathParam(ge=1), db: sqlite3.Connection = Depends(get_db)) -> GradeOut:
    return GradeOut(**dict(fetch_grade_or_404(grade_id, db)))


@app.post("/api/items", status_code=201, tags=["grades"], summary="Додати оцінку")
def create_grade(data: GradeCreate, db: sqlite3.Connection = Depends(get_db)) -> GradeOut:
    if db.execute("SELECT 1 FROM students WHERE id = ?", (data.student_id,)).fetchone() is None:
        log.warning("Студента id=%s не знайдено при створенні оцінки", data.student_id)
        raise HTTPException(status_code=404, detail="Студента не знайдено")
    if db.execute("SELECT 1 FROM subjects WHERE id = ?", (data.subject_id,)).fetchone() is None:
        log.warning("Предмет id=%s не знайдено при створенні оцінки", data.subject_id)
        raise HTTPException(status_code=404, detail="Предмет не знайдено")

    cur = db.execute(
        "INSERT INTO grades (student_id, subject_id, score, comment) VALUES (?, ?, ?, ?)",
        (data.student_id, data.subject_id, data.score, data.comment.strip()),
    )
    db.commit()
    log.info("Створено оцінку id=%s (student=%s, score=%s)", cur.lastrowid, data.student_id, data.score)
    return GradeOut(**dict(fetch_grade_or_404(cur.lastrowid, db)))


@app.put("/api/items/{grade_id}", tags=["grades"], summary="Повністю замінити оцінку")
def replace_grade(
    data: GradeCreate,
    grade_id: int = PathParam(ge=1),
    db: sqlite3.Connection = Depends(get_db),
) -> GradeOut:
    fetch_grade_or_404(grade_id, db)
    if db.execute("SELECT 1 FROM students WHERE id = ?", (data.student_id,)).fetchone() is None:
        raise HTTPException(status_code=404, detail="Студента не знайдено")
    if db.execute("SELECT 1 FROM subjects WHERE id = ?", (data.subject_id,)).fetchone() is None:
        raise HTTPException(status_code=404, detail="Предмет не знайдено")

    db.execute(
        "UPDATE grades SET student_id = ?, subject_id = ?, score = ?, comment = ? WHERE id = ?",
        (data.student_id, data.subject_id, data.score, data.comment.strip(), grade_id),
    )
    db.commit()
    log.info("Повністю оновлено оцінку id=%s", grade_id)
    return GradeOut(**dict(fetch_grade_or_404(grade_id, db)))


@app.patch("/api/items/{grade_id}", tags=["grades"], summary="Частково змінити оцінку")
def patch_grade(
    data: GradePatch,
    grade_id: int = PathParam(ge=1),
    db: sqlite3.Connection = Depends(get_db),
) -> GradeOut:
    row = fetch_grade_or_404(grade_id, db)
    changes = data.model_dump(exclude_unset=True)
    new_score = changes["score"] if "score" in changes else row["score"]
    new_comment = changes["comment"].strip() if "comment" in changes and changes["comment"] is not None else row["comment"]

    db.execute("UPDATE grades SET score = ?, comment = ? WHERE id = ?", (new_score, new_comment, grade_id))
    db.commit()
    log.info("Частково оновлено оцінку id=%s: %s", grade_id, changes)
    return GradeOut(**dict(fetch_grade_or_404(grade_id, db)))


@app.delete("/api/items/{grade_id}", status_code=204, tags=["grades"], summary="Видалити оцінку")
def delete_grade(grade_id: int = PathParam(ge=1), db: sqlite3.Connection = Depends(get_db)) -> None:
    cur = db.execute("DELETE FROM grades WHERE id = ?", (grade_id,))
    db.commit()
    if cur.rowcount == 0:
        log.warning("Спроба видалити неіснуючу оцінку id=%s", grade_id)
        raise HTTPException(status_code=404, detail="Оцінку не знайдено")
    log.info("Видалено оцінку id=%s", grade_id)
