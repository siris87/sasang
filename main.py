from contextlib import asynccontextmanager
import os, sqlite3, stat, tempfile, uvicorn
from datetime import datetime, timedelta
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from apscheduler.schedulers.background import BackgroundScheduler
import pyzipper
from src.database.session import init_db, SessionLocal, DB_PATH
from src.api.auth import router as auth_router, get_session, init_admin
from src.api.apt import router as apt_router, expire_provisional

PUBLIC_PATHS = {"/login", "/api/auth/login"}

BACKUP_DIR = os.path.join(os.path.dirname(DB_PATH), "backups")
BACKUP_KEEP = 144  # 10분 × 144 = 24시간치
BACKUP_PASSWORD = "myapp2024"  # 백업 파일 암호

scheduler = BackgroundScheduler()


def _run_expiry():
    db = SessionLocal()
    try:
        expire_provisional(db)
    finally:
        db.close()


def _run_backup():
    try:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        os.chmod(BACKUP_DIR, stat.S_IRWXU)

        ts = datetime.now().strftime("%Y%m%d_%H%M")
        zip_path = os.path.join(BACKUP_DIR, f"myapp_backup_{ts}.zip")

        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
            tmp_path = tmp.name

        src = sqlite3.connect(DB_PATH)
        dst = sqlite3.connect(tmp_path)
        src.backup(dst)
        dst.close()
        src.close()

        with pyzipper.AESZipFile(zip_path, "w",
                                  compression=pyzipper.ZIP_DEFLATED,
                                  encryption=pyzipper.WZ_AES) as zf:
            zf.setpassword(BACKUP_PASSWORD.encode())
            zf.write(tmp_path, f"myapp_backup_{ts}.db")

        os.remove(tmp_path)
        os.chmod(zip_path, stat.S_IRUSR | stat.S_IWUSR)

        # 오래된 백업 삭제
        files = sorted(
            f for f in os.listdir(BACKUP_DIR)
            if f.startswith("myapp_backup_") and f.endswith(".zip")
        )
        for old in files[:-BACKUP_KEEP]:
            try:
                os.remove(os.path.join(BACKUP_DIR, old))
            except OSError:
                pass
    except Exception as e:
        print(f"[backup] 오류: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    db = SessionLocal()
    try:
        init_admin(db)
    finally:
        db.close()
    scheduler.add_job(_run_expiry, "interval", minutes=1, id="apt_expiry", replace_existing=True)
    scheduler.add_job(_run_backup, "interval", minutes=10, id="auto_backup", replace_existing=True,
                      next_run_time=datetime.now() + timedelta(seconds=10))
    scheduler.start()
    yield
    scheduler.shutdown(wait=False)


app = FastAPI(title="myapp", lifespan=lifespan)


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    if path in PUBLIC_PATHS or path.startswith("/static"):
        return await call_next(request)
    if not get_session(request.cookies.get("session_token")):
        if path.startswith("/api/"):
            return JSONResponse({"detail": "로그인이 필요합니다"}, status_code=401)
        return RedirectResponse("/login")
    return await call_next(request)


app.include_router(auth_router, prefix="/api/auth", tags=["auth"])
app.include_router(apt_router, prefix="/api/apt", tags=["apt"])

app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/login")
def login_page():
    return FileResponse("static/login.html")


@app.get("/")
def root():
    return FileResponse("static/index.html")


if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8090, reload=False)
