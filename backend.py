from fastapi                 import FastAPI, Form, HTTPException, Depends, Request
from fastapi.responses       import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pathlib                 import Path as FilePath
from pydantic                import BaseModel
from authentication import get_current_user ,limiter ,router as auth_router
from contextlib import asynccontextmanager
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from psycopg import Connection
from database import create_pool, get_database_settings, get_db

@asynccontextmanager
async def lifespan (app:FastAPI):
    settings = get_database_settings()
    pool = create_pool(settings)
    try:
        pool.open(wait=True, timeout=settings.POOL_STARTUP_TIMEOUT_SECONDS)
        app.state.db_pool = pool
        yield
    finally:
        try:
            pool.close(timeout=settings.POOL_CLOSE_TIMEOUT_SECONDS)
        finally:
            app.state.db_pool = None

app = FastAPI(lifespan=lifespan)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)
app.include_router(auth_router)

class Tasks(BaseModel):
    Title     : str
    Completed : bool

@app.get("/")
def home():
    target = (FilePath(__file__).parent / "index.html").resolve()
    if not target.exists():
        raise HTTPException(status_code=404,detail="File not found. ")
    return FileResponse (target)

@app.get("/app.js")
def serve_app_js():
    target = (FilePath(__file__).parent / "app.js").resolve()
    if not target.exists():
        raise HTTPException(status_code=404, detail="app.js not found.")
    return FileResponse(target, media_type="application/javascript")

@app.get("/styles.css")
def serve_styles_css():
    target = (FilePath(__file__).parent / "styles.css").resolve()
    if not target.exists():
        raise HTTPException(status_code=404, detail="styles.css not found.")
    return FileResponse(target, media_type="text/css")

@app.post("/add")
@limiter.limit("10/minute")
def add_task (
    request: Request,
    Title: str = Form(min_length=1),
    Completed: bool = Form(False),
    user_id: int = Depends(get_current_user),
    conn: Connection = Depends(get_db),
):
    Title = Title.strip()
    if not Title:
        raise HTTPException(status_code=422, detail="Title cannot be empty.")
    task = Tasks (Title=Title,Completed=Completed)
    locked_user = conn.execute(
        "SELECT id FROM users WHERE id = %s FOR UPDATE",
        (user_id,),
    ).fetchone()
    if not locked_user:
        raise HTTPException(status_code=401, detail="Invalid token")

    next_num = conn.execute(
        'SELECT COALESCE(MAX("UserTaskNumber"), 0) + 1 AS next_number '
        "FROM tasks WHERE user_id = %s",
        (user_id,),
    ).fetchone()["next_number"]
    conn.execute(
        'INSERT INTO tasks (user_id, "Title", "UserTaskNumber", "Completed") '
        "VALUES (%s, %s, %s, %s)",
        (user_id, task.Title, next_num, task.Completed),
    )
    return {"message" : f"{task.Title} Added successfully" }

@app.get("/tasks")
@limiter.limit("10/minute")
def show_tasks (
    request: Request,
    user_id: int = Depends(get_current_user),
    conn: Connection = Depends(get_db),
):
    rows = conn.execute(
        'SELECT id, "UserTaskNumber", user_id, "Title", "Completed" '
        'FROM tasks WHERE user_id = %s ORDER BY "UserTaskNumber"',
        (user_id,),
    ).fetchall()
    return [dict(row) for row in rows]

@app.put("/complete/{task_id}")
@limiter.limit("10/minute")
def complete_task(
    request: Request,
    task_id: int,
    user_id: int = Depends(get_current_user),
    conn: Connection = Depends(get_db),
):
    row = conn.execute(
        'UPDATE tasks SET "Completed" = TRUE WHERE id = %s AND user_id = %s RETURNING id',
        (task_id, user_id),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="No such task found.")
    return {"message": "Updated", "id" : task_id}

@app.delete("/delete/{task_id}")
@limiter.limit("10/minute")
def delete_task(
    request: Request,
    task_id: int,
    user_id: int = Depends(get_current_user),
    conn: Connection = Depends(get_db),
):
    locked_user = conn.execute(
        "SELECT id FROM users WHERE id = %s FOR UPDATE",
        (user_id,),
    ).fetchone()
    if not locked_user:
        raise HTTPException(status_code=404, detail="No such task found.")

    deleted = conn.execute(
        'DELETE FROM tasks WHERE id = %s AND user_id = %s '
        'RETURNING "UserTaskNumber"',
        (task_id, user_id),
    ).fetchone()
    if not deleted:
        raise HTTPException(status_code=404, detail="No such task found.")

    conn.execute(
        'UPDATE tasks SET "UserTaskNumber" = "UserTaskNumber" - 1 '
        'WHERE user_id = %s AND "UserTaskNumber" > %s',
        (user_id, deleted["UserTaskNumber"]),
    )
    return {"message" : "Deleted", "id" : task_id}



