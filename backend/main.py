"""
文档压缩服务 - FastAPI 后端
"""

import base64
import hashlib
import hmac
import os
import secrets
import sqlite3
import uuid
import shutil
import asyncio
from pathlib import Path
from typing import Dict, Any, Optional, Tuple
from datetime import datetime, timedelta

from fastapi import FastAPI, UploadFile, File, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware

from compressor import compress_document

# 应用配置
TEMP_DIR = Path(__file__).parent / "temp"
FRONTEND_DIR = Path(__file__).parent.parent / "frontend"
DB_PATH = Path(__file__).parent / "users.db"
SESSION_COOKIE_NAME = "doccompressor_session"
SESSION_MAX_AGE_SECONDS = 7 * 24 * 60 * 60  # 7 days
SESSION_SECRET = os.environ.get("DOC_COMPRESSOR_SECRET", "change-me-in-env")
PASSWORD_ITERATIONS = int(os.environ.get("DOC_COMPRESSOR_PBKDF2_ITERATIONS", "200000"))
ALLOWED_EXTENSIONS = {".pdf", ".docx"}
MAX_FILE_SIZE = 200 * 1024 * 1024  # 200MB
TASK_EXPIRE_MINUTES = 30

# 确保临时目录存在
TEMP_DIR.mkdir(exist_ok=True)

# 任务存储
tasks: Dict[str, Dict[str, Any]] = {}

# 创建 FastAPI 应用
app = FastAPI(
    title="文档压缩服务",
    description="支持 PDF 和 DOCX 文件的图片压缩",
    version="1.0.0"
)

# ----------- Access Restriction Middleware (SQLite Users + Cookie Session) -----------
def _db_connect() -> sqlite3.Connection:
    con = sqlite3.connect(str(DB_PATH))
    con.row_factory = sqlite3.Row
    return con


def _ensure_users_schema() -> None:
    """
    Ensure DB and table exist. Also add v2 password hash columns for secure storage.
    Keeps legacy `password` column for backward compatibility.
    """
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = _db_connect()
    try:
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        cols = {row["name"] for row in con.execute("PRAGMA table_info(users)").fetchall()}
        # v2 secure columns
        if "password_hash" not in cols:
            con.execute("ALTER TABLE users ADD COLUMN password_hash TEXT")
        if "salt" not in cols:
            con.execute("ALTER TABLE users ADD COLUMN salt TEXT")
        if "iterations" not in cols:
            con.execute("ALTER TABLE users ADD COLUMN iterations INTEGER")
        if "algo" not in cols:
            con.execute("ALTER TABLE users ADD COLUMN algo TEXT")
        con.commit()
    finally:
        con.close()


def _has_any_users() -> bool:
    _ensure_users_schema()
    con = _db_connect()
    try:
        row = con.execute("SELECT 1 FROM users LIMIT 1").fetchone()
        return row is not None
    finally:
        con.close()


def _pbkdf2_hash(password: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)


def _verify_user_password(username: str, password: str) -> bool:
    """
    Verify against users table.
    - Prefer v2 PBKDF2 columns if present
    - Fallback to legacy plaintext `password`
    - Auto-migrate legacy plaintext to PBKDF2 on successful login
    """
    _ensure_users_schema()
    con = _db_connect()
    try:
        row = con.execute(
            "SELECT id, username, password, password_hash, salt, iterations, algo FROM users WHERE username = ?",
            (username,),
        ).fetchone()
        if row is None:
            return False

        # v2
        if row["password_hash"] and row["salt"] and row["iterations"]:
            if (row["algo"] or "pbkdf2_sha256") != "pbkdf2_sha256":
                return False
            salt = _b64url_decode(str(row["salt"]))
            if not salt:
                return False
            expected = _b64url_decode(str(row["password_hash"]))
            if not expected:
                return False
            actual = _pbkdf2_hash(password, salt, int(row["iterations"]))
            return hmac.compare_digest(actual, expected)

        # legacy plaintext
        legacy_ok = hmac.compare_digest(str(row["password"]), password)
        if not legacy_ok:
            return False

        # Auto-migrate to v2 (keep legacy password non-null but blank it)
        salt = secrets.token_bytes(16)
        iters = PASSWORD_ITERATIONS
        pwd_hash = _pbkdf2_hash(password, salt, iters)
        con.execute(
            """
            UPDATE users
            SET password = ?, password_hash = ?, salt = ?, iterations = ?, algo = ?
            WHERE id = ?
            """,
            ("", _b64url_encode(pwd_hash), _b64url_encode(salt), iters, "pbkdf2_sha256", int(row["id"])),
        )
        con.commit()
        return True
    finally:
        con.close()

def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64url_decode(data: str) -> Optional[bytes]:
    # pad base64
    padded = data + "=" * (-len(data) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except Exception:
        return None


def _sign_session(username: str, exp: int) -> str:
    msg = f"{username}|{exp}".encode("utf-8")
    key = SESSION_SECRET.encode("utf-8")
    sig = hmac.new(key, msg, hashlib.sha256).digest()
    token = f"{username}|{exp}|{_b64url_encode(sig)}".encode("utf-8")
    return _b64url_encode(token)


def _verify_session(token: str) -> Optional[str]:
    raw = _b64url_decode(token)
    if not raw:
        return None
    try:
        decoded = raw.decode("utf-8")
    except Exception:
        return None
    parts = decoded.split("|")
    if len(parts) != 3:
        return None
    username, exp_str, sig_b64 = parts
    try:
        exp = int(exp_str)
    except Exception:
        return None
    if exp < int(datetime.now().timestamp()):
        return None
    msg = f"{username}|{exp}".encode("utf-8")
    expected_sig = hmac.new(SESSION_SECRET.encode("utf-8"), msg, hashlib.sha256).digest()
    provided_sig = _b64url_decode(sig_b64)
    if not provided_sig:
        return None
    if not hmac.compare_digest(expected_sig, provided_sig):
        return None
    return username


def _parse_basic_auth(auth_header: Optional[str]) -> Optional[Tuple[str, str]]:
    """
    Parse HTTP Basic Auth header.
    Returns (username, password) or None if invalid/missing.
    """
    if not auth_header:
        return None
    if not auth_header.lower().startswith("basic "):
        return None
    token = auth_header.split(" ", 1)[1].strip()
    if not token:
        return None
    try:
        decoded = base64.b64decode(token).decode("utf-8")
    except Exception:
        return None
    if ":" not in decoded:
        return None
    username, password = decoded.split(":", 1)
    return username, password


def _wants_html(request: Request) -> bool:
    accept = (request.headers.get("accept") or "").lower()
    # Browser navigation typically accepts text/html
    return "text/html" in accept or "*/*" in accept or accept == ""


def _unauthorized_response(request: Request) -> Response:
    # For API endpoints, always return JSON 401 (avoid fetch following redirects to HTML)
    api_prefixes = ("/upload", "/status", "/download")
    if request.url.path.startswith(api_prefixes) or "application/json" in (request.headers.get("accept") or "").lower():
        return JSONResponse(status_code=401, content={"detail": "Unauthorized"})

    # For browser page loads, redirect to /login with next=
    if _wants_html(request) and request.method.upper() == "GET":
        next_path = request.url.path
        if request.url.query:
            next_path = f"{next_path}?{request.url.query}"
        return RedirectResponse(url=f"/login?next={next_path}", status_code=302)
    # For API callers
    return JSONResponse(status_code=401, content={"detail": "Unauthorized"})


@app.middleware("http")
async def access_restriction_middleware(request: Request, call_next):
    # Always allow CORS preflight
    if request.method.upper() == "OPTIONS":
        return await call_next(request)

    # Public endpoints
    if request.url.path in ("/health", "/login", "/logout"):
        return await call_next(request)

    # If DB has no users, fail closed with a clear error.
    if not _has_any_users():
        return JSONResponse(
            status_code=503,
            content={"detail": "用户数据库为空：请使用 backend/create_user.py 创建用户"},
        )

    # 1) Cookie session
    session_token = request.cookies.get(SESSION_COOKIE_NAME)
    if session_token:
        username = _verify_session(session_token)
        if username:
            return await call_next(request)

    # 2) Fallback: HTTP Basic Auth (useful for curl)
    creds = _parse_basic_auth(request.headers.get("Authorization"))
    if creds is not None:
        username, password = creds
        if _verify_user_password(username, password):
            return await call_next(request)

    return _unauthorized_response(request)

# ----------- end middleware -----------

# CORS 配置
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def validate_file(filename: str, file_size: int) -> None:
    """验证上传的文件"""
    ext = os.path.splitext(filename)[1].lower()
    
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件类型。仅支持: {', '.join(ALLOWED_EXTENSIONS)}"
        )
    
    if file_size > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=400,
            detail=f"文件太大。最大支持 {MAX_FILE_SIZE // 1024 // 1024}MB"
        )


def cleanup_expired_tasks():
    """清理过期任务"""
    now = datetime.now()
    expired_tasks = []
    
    for task_id, task in tasks.items():
        if now - task["created_at"] > timedelta(minutes=TASK_EXPIRE_MINUTES):
            expired_tasks.append(task_id)
    
    for task_id in expired_tasks:
        task = tasks.pop(task_id, None)
        if task and "task_dir" in task:
            shutil.rmtree(task["task_dir"], ignore_errors=True)


async def process_compression(task_id: str, input_path: str, original_filename: str, task_dir: str):
    """异步处理压缩任务"""
    try:
        tasks[task_id]["status"] = "processing"
        tasks[task_id]["progress"] = 10
        
        # 在线程池中执行压缩
        loop = asyncio.get_event_loop()
        results = await loop.run_in_executor(
            None,
            compress_document,
            input_path,
            task_dir,
            original_filename
        )
        
        tasks[task_id]["progress"] = 90
        tasks[task_id]["results"] = results
        tasks[task_id]["status"] = "completed"
        tasks[task_id]["progress"] = 100
        
    except Exception as e:
        tasks[task_id]["status"] = "error"
        tasks[task_id]["error"] = str(e)


@app.post("/upload")
async def upload_file(file: UploadFile = File(...)):
    """
    上传文件并开始压缩
    
    Returns:
        task_id: 任务ID，用于查询状态和下载
    """
    # 清理过期任务
    cleanup_expired_tasks()
    
    # 读取文件内容以获取大小
    content = await file.read()
    file_size = len(content)
    
    # 验证文件
    validate_file(file.filename, file_size)
    
    # 创建任务
    task_id = str(uuid.uuid4())
    task_dir = TEMP_DIR / task_id
    task_dir.mkdir(exist_ok=True)
    
    # 保存上传的文件
    input_path = task_dir / f"original_{file.filename}"
    with open(input_path, "wb") as f:
        f.write(content)
    
    # 初始化任务状态
    tasks[task_id] = {
        "status": "pending",
        "progress": 0,
        "original_filename": file.filename,
        "original_size": file_size,
        "task_dir": str(task_dir),
        "created_at": datetime.now(),
        "results": None,
        "error": None
    }
    
    # 启动异步压缩任务
    asyncio.create_task(
        process_compression(task_id, str(input_path), file.filename, str(task_dir))
    )
    
    return JSONResponse({
        "task_id": task_id,
        "message": "文件上传成功，正在压缩..."
    })

@app.get("/login")
async def login_page(request: Request, next: str = "/"):
    # If already logged in, go to next
    session_token = request.cookies.get(SESSION_COOKIE_NAME)
    if session_token and _verify_session(session_token):
        return RedirectResponse(url=next or "/", status_code=302)

    error = request.query_params.get("error", "")
    # Basic XSS-avoidance for reflected values
    def esc(s: str) -> str:
        return (
            (s or "")
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;")
            .replace("'", "&#39;")
        )

    next_safe = esc(next or "/")
    show_error = error == "1"

    html = f"""<!doctype html>
<html lang="zh-CN">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width,initial-scale=1" />
    <title>登录 - DocCompress</title>
    <style>
      :root {{
        --bg1: #0b1220;
        --bg2: #0f2a4a;
        --card: rgba(255,255,255,.08);
        --border: rgba(255,255,255,.14);
        --text: rgba(255,255,255,.92);
        --muted: rgba(255,255,255,.70);
        --shadow: 0 18px 60px rgba(0,0,0,.55);
        --accent: #60a5fa;
        --accent2: #a78bfa;
        --danger: #fb7185;
      }}
      * {{ box-sizing: border-box; }}
      html, body {{ height: 100%; }}
      body {{
        margin: 0;
        font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, "Helvetica Neue", Arial, "Noto Sans", "Apple Color Emoji", "Segoe UI Emoji";
        color: var(--text);
        background:
          radial-gradient(1200px 600px at 15% 10%, rgba(96,165,250,.35), transparent 60%),
          radial-gradient(900px 500px at 80% 0%, rgba(167,139,250,.28), transparent 55%),
          linear-gradient(160deg, var(--bg1), var(--bg2));
        display: grid;
        place-items: center;
        padding: 28px;
      }}
      .wrap {{ width: 100%; max-width: 420px; }}
      .brand {{
        display: flex;
        align-items: center;
        gap: 12px;
        margin-bottom: 14px;
      }}
      .logo {{
        width: 44px;
        height: 44px;
        border-radius: 14px;
        background: linear-gradient(135deg, rgba(96,165,250,1), rgba(167,139,250,1));
        box-shadow: 0 10px 30px rgba(96,165,250,.25);
      }}
      .title {{
        font-size: 18px;
        font-weight: 700;
        letter-spacing: .2px;
      }}
      .subtitle {{
        margin-top: 2px;
        font-size: 13px;
        color: var(--muted);
      }}
      .card {{
        background: var(--card);
        border: 1px solid var(--border);
        border-radius: 18px;
        box-shadow: var(--shadow);
        backdrop-filter: blur(14px);
        padding: 18px;
      }}
      .card h1 {{
        margin: 0 0 6px 0;
        font-size: 20px;
      }}
      .card p {{
        margin: 0 0 16px 0;
        color: var(--muted);
        font-size: 13px;
        line-height: 1.5;
      }}
      .field {{
        margin-top: 12px;
      }}
      label {{
        display: block;
        font-size: 12px;
        color: var(--muted);
        margin: 0 0 6px 2px;
      }}
      input {{
        width: 100%;
        padding: 12px 12px;
        border-radius: 12px;
        border: 1px solid rgba(255,255,255,.18);
        background: rgba(15, 23, 42, .45);
        color: var(--text);
        outline: none;
        transition: border-color .15s ease, box-shadow .15s ease, transform .05s ease;
      }}
      input:focus {{
        border-color: rgba(96,165,250,.75);
        box-shadow: 0 0 0 4px rgba(96,165,250,.18);
      }}
      .row {{
        display: flex;
        gap: 10px;
        align-items: center;
        margin-top: 14px;
      }}
      button {{
        width: 100%;
        padding: 12px 14px;
        border: 0;
        border-radius: 12px;
        font-weight: 700;
        color: rgba(10, 15, 25, .95);
        background: linear-gradient(135deg, rgba(96,165,250,1), rgba(167,139,250,1));
        cursor: pointer;
        box-shadow: 0 10px 30px rgba(96,165,250,.22);
        transition: transform .08s ease, filter .15s ease;
      }}
      button:hover {{ filter: brightness(1.02); }}
      button:active {{ transform: translateY(1px); }}
      .error {{
        margin-top: 12px;
        padding: 10px 12px;
        border-radius: 12px;
        border: 1px solid rgba(251,113,133,.45);
        background: rgba(251,113,133,.10);
        color: rgba(255,255,255,.92);
        font-size: 13px;
        line-height: 1.4;
      }}
      .hint {{
        margin-top: 14px;
        font-size: 12px;
        color: rgba(255,255,255,.62);
        text-align: center;
      }}
      .hint code {{
        padding: 2px 6px;
        border-radius: 8px;
        background: rgba(255,255,255,.10);
        border: 1px solid rgba(255,255,255,.14);
      }}
    </style>
  </head>
  <body>
    <div class="wrap">
      <div class="brand">
        <div class="logo" aria-hidden="true"></div>
        <div>
          <div class="title">DocCompress</div>
          <div class="subtitle">智能文档压缩服务 · 安全登录</div>
        </div>
      </div>
      <div class="card">
        <h1>登录</h1>
        <p>请输入你的账号信息以继续使用文档压缩服务。</p>
        <form method="post" action="/login" autocomplete="on">
          <input type="hidden" name="next" value="{next_safe}" />
          <div class="field">
            <label for="username">用户名</label>
            <input id="username" name="username" type="text" inputmode="text" autocomplete="username" required />
          </div>
          <div class="field">
            <label for="password">密码</label>
            <input id="password" name="password" type="password" autocomplete="current-password" required />
          </div>
          {"<div class='error'>账号或密码错误，请重试。</div>" if show_error else ""}
          <div class="row">
            <button type="submit">登录并继续</button>
          </div>
        </form>
        <div class="hint">账号由 <code>SQLite users.db</code> 管理（使用 <code>backend/create_user.py</code> 创建）</div>
      </div>
    </div>
    <script>
      // Auto-focus for better UX
      const u = document.getElementById('username');
      if (u) u.focus();
    </script>
  </body>
</html>
"""
    return HTMLResponse(content=html, status_code=200)


@app.post("/login")
async def login_action(request: Request):
    form = await request.form()
    username = str(form.get("username") or "").strip()
    password = str(form.get("password") or "").strip()
    next_url = str(form.get("next") or "/").strip() or "/"

    # Fail closed if no users configured
    if not _has_any_users():
        return JSONResponse(
            status_code=503,
            content={"detail": "用户数据库为空：请使用 backend/create_user.py 创建用户"},
        )

    if not _verify_user_password(username, password):
        return RedirectResponse(url=f"/login?error=1&next={next_url}", status_code=302)

    exp = int(datetime.now().timestamp()) + SESSION_MAX_AGE_SECONDS
    token = _sign_session(username, exp)
    resp = RedirectResponse(url=next_url, status_code=302)
    resp.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=False,
        path="/",
    )
    return resp


@app.get("/logout")
async def logout():
    resp = RedirectResponse(url="/login", status_code=302)
    resp.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return resp


@app.get("/health")
async def health():
    return JSONResponse({"status": "ok"})


@app.get("/status/{task_id}")
async def get_status(task_id: str):
    """
    获取压缩任务状态
    """
    if task_id not in tasks:
        raise HTTPException(status_code=404, detail="任务不存在")
    
    task = tasks[task_id]
    
    response = {
        "status": task["status"],
        "progress": task["progress"],
        "original_filename": task["original_filename"],
        "original_size": task["original_size"],
    }
    
    if task["status"] == "completed" and task["results"]:
        response["results"] = {}
        for level, result in task["results"].items():
            if result:
                response["results"][level] = {
                    "filename": result["filename"],
                    "size": result["size"],
                    "reduction": round((1 - result["size"] / task["original_size"]) * 100, 1)
                }
    
    if task["status"] == "error":
        response["error"] = task["error"]
    
    return JSONResponse(response)


@app.get("/download/{task_id}/{level}")
async def download_file(task_id: str, level: str):
    """
    下载压缩后的文件
    
    Args:
        task_id: 任务ID
        level: 压缩级别 (extreme, medium, basic)
    """
    if task_id not in tasks:
        raise HTTPException(status_code=404, detail="任务不存在")
    
    task = tasks[task_id]
    
    if task["status"] != "completed":
        raise HTTPException(status_code=400, detail="任务尚未完成")
    
    if level not in ["extreme", "medium", "basic"]:
        raise HTTPException(status_code=400, detail="无效的压缩级别")
    
    if not task["results"] or not task["results"].get(level):
        raise HTTPException(status_code=404, detail="压缩文件不存在")
    
    result = task["results"][level]
    file_path = result["path"]
    
    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="文件已过期")
    
    return FileResponse(
        path=file_path,
        filename=result["filename"],
        media_type="application/octet-stream"
    )


# 挂载前端静态文件
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)

