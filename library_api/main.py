from contextlib import asynccontextmanager
from datetime import datetime
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sqlite3
import time

from fastapi import Depends, FastAPI, HTTPException, Path as PathParam, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "library.db"
CURRENT_YEAR = datetime.now().year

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
log = logging.getLogger("library_api")


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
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
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS books (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                author TEXT NOT NULL,
                year INTEGER NOT NULL,
                available INTEGER NOT NULL DEFAULT 1
            )
            """
        )
        count = conn.execute("SELECT COUNT(*) AS cnt FROM books").fetchone()["cnt"]
        if count == 0:
            seed_books = [
                ("Кобзар", "Тарас Шевченко", 1840, 1),
                ("Тіні забутих предків", "Михайло Коцюбинський", 1911, 1),
                ("Clean Code", "Robert C. Martin", 2008, 0),
            ]
            conn.executemany(
                "INSERT INTO books (title, author, year, available) VALUES (?, ?, ?, ?)",
                seed_books,
            )
        conn.commit()
        log.info("Базу даних ініціалізовано: %s", DB_PATH.name)
    except Exception:
        log.exception("Помилка ініціалізації бази даних")
        raise
    finally:
        conn.close()

    yield
    log.info("Сервер зупиняється")


app = FastAPI(title="Library API", version="1.0", lifespan=lifespan)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = (time.perf_counter() - start) * 1000
    log.info("%s %s -> %s (%.1f ms)", request.method, request.url.path, response.status_code, elapsed_ms)
    return response


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception):
    log.exception("Непередбачена помилка під час %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Внутрішня помилка сервера"})


class BookCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200, examples=["Майстер і Маргарита"])
    author: str = Field(min_length=1, max_length=150, examples=["Михайло Булгаков"])
    year: int = Field(ge=1450, le=CURRENT_YEAR, examples=[1967])
    available: bool = True


class BookUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    author: str | None = Field(default=None, min_length=1, max_length=150)
    year: int | None = Field(default=None, ge=1450, le=CURRENT_YEAR)
    available: bool | None = None


class Book(BaseModel):
    id: int
    title: str
    author: str
    year: int
    available: bool


def row_to_book(row: sqlite3.Row) -> Book:
    return Book(
        id=row["id"],
        title=row["title"],
        author=row["author"],
        year=row["year"],
        available=bool(row["available"]),
    )


def get_book_or_404(book_id: int, db: sqlite3.Connection) -> sqlite3.Row:
    row = db.execute("SELECT id, title, author, year, available FROM books WHERE id = ?", (book_id,)).fetchone()
    if row is None:
        log.warning("Книжку з id=%s не знайдено", book_id)
        raise HTTPException(status_code=404, detail="Книжку не знайдено")
    return row


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(BASE_DIR / "index.html")


@app.get("/api/books", tags=["books"], summary="Список книжок")
def list_books(
    author: str | None = Query(default=None, description="Фільтр за автором (частковий збіг)"),
    available: bool | None = Query(default=None, description="Фільтр за доступністю"),
    db: sqlite3.Connection = Depends(get_db),
) -> list[Book]:
    sql = "SELECT id, title, author, year, available FROM books WHERE 1=1"
    params: list[object] = []

    if author is not None and author.strip():
        sql += " AND LOWER(author) LIKE LOWER(?)"
        params.append(f"%{author.strip()}%")
    if available is not None:
        sql += " AND available = ?"
        params.append(int(available))

    sql += " ORDER BY id"
    rows = db.execute(sql, params).fetchall()
    return [row_to_book(r) for r in rows]


@app.get("/api/books/{book_id}", tags=["books"], summary="Одна книжка")
def get_book(
    book_id: int = PathParam(ge=1),
    db: sqlite3.Connection = Depends(get_db),
) -> Book:
    row = get_book_or_404(book_id, db)
    return row_to_book(row)


@app.post("/api/books", status_code=201, tags=["books"], summary="Додати книжку")
def create_book(data: BookCreate, db: sqlite3.Connection = Depends(get_db)) -> Book:
    try:
        cur = db.execute(
            "INSERT INTO books (title, author, year, available) VALUES (?, ?, ?, ?)",
            (data.title.strip(), data.author.strip(), data.year, int(data.available)),
        )
        db.commit()
        book_id = cur.lastrowid
        log.info("Створено книжку id=%s: %r (%s)", book_id, data.title, data.year)
        row = get_book_or_404(book_id, db)
        return row_to_book(row)
    except HTTPException:
        raise
    except Exception:
        db.rollback()
        log.exception("Помилка під час створення книжки")
        raise HTTPException(status_code=500, detail="Не вдалося створити книжку")


@app.patch("/api/books/{book_id}/borrow", tags=["books"], summary="Взяти книжку")
def borrow_book(
    book_id: int = PathParam(ge=1),
    db: sqlite3.Connection = Depends(get_db),
) -> Book:
    row = get_book_or_404(book_id, db)
    if not bool(row["available"]):
        log.warning("Спроба взяти вже видану книжку id=%s", book_id)
        raise HTTPException(status_code=409, detail="Книжку вже взято")

    db.execute("UPDATE books SET available = 0 WHERE id = ?", (book_id,))
    db.commit()
    log.info("Книжку id=%s видано (available=False)", book_id)
    updated = get_book_or_404(book_id, db)
    return row_to_book(updated)


@app.put("/api/books/{book_id}", tags=["books"], summary="Повністю замінити книжку")
def replace_book(
    data: BookCreate,
    book_id: int = PathParam(ge=1),
    db: sqlite3.Connection = Depends(get_db),
) -> Book:
    get_book_or_404(book_id, db)
    db.execute(
        "UPDATE books SET title = ?, author = ?, year = ?, available = ? WHERE id = ?",
        (data.title.strip(), data.author.strip(), data.year, int(data.available), book_id),
    )
    db.commit()
    log.info("Повністю оновлено книжку id=%s", book_id)
    updated = get_book_or_404(book_id, db)
    return row_to_book(updated)


@app.patch("/api/books/{book_id}", tags=["books"], summary="Частково змінити книжку")
def update_book(
    data: BookUpdate,
    book_id: int = PathParam(ge=1),
    db: sqlite3.Connection = Depends(get_db),
) -> Book:
    row = get_book_or_404(book_id, db)
    changes = data.model_dump(exclude_unset=True)
    if not changes:
        return row_to_book(row)

    new_title = changes["title"].strip() if "title" in changes else row["title"]
    new_author = changes["author"].strip() if "author" in changes else row["author"]
    new_year = changes["year"] if "year" in changes else row["year"]
    new_available = int(changes["available"]) if "available" in changes else row["available"]

    db.execute(
        "UPDATE books SET title = ?, author = ?, year = ?, available = ? WHERE id = ?",
        (new_title, new_author, new_year, new_available, book_id),
    )
    db.commit()
    log.info("Частково оновлено книжку id=%s: %s", book_id, changes)
    updated = get_book_or_404(book_id, db)
    return row_to_book(updated)


@app.delete("/api/books/{book_id}", status_code=204, tags=["books"], summary="Видалити книжку")
def delete_book(
    book_id: int = PathParam(ge=1),
    db: sqlite3.Connection = Depends(get_db),
) -> None:
    cur = db.execute("DELETE FROM books WHERE id = ?", (book_id,))
    db.commit()
    if cur.rowcount == 0:
        log.warning("Спроба видалити неіснуючу книжку id=%s", book_id)
        raise HTTPException(status_code=404, detail="Книжку не знайдено")
    log.info("Видалено книжку id=%s", book_id)
