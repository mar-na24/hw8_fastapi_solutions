# Library API (FastAPI + SQLite)

## Запуск
```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
fastapi dev main.py
```
- Swagger UI: `http://127.0.0.1:8000/docs`
- Інтерфейс: `http://127.0.0.1:8000/`

## Ендпоінти
- `GET /api/books` — список книжок (`?author=`, `?available=`)
- `GET /api/books/{book_id}` — одна книжка (`404` якщо немає)
- `POST /api/books` — додати книжку (`201`, рік `1450..поточний`, інакше `422`)
- `PATCH /api/books/{book_id}/borrow` — взяти книжку (`409` якщо вже видана)
- `PUT /api/books/{book_id}` — повна заміна книжки
- `PATCH /api/books/{book_id}` — часткове оновлення книжки
- `DELETE /api/books/{book_id}` — видалення (`204`, `404` якщо немає)
