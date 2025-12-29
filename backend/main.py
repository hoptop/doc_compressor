"""
文档压缩服务 - FastAPI 后端
"""

import os
import uuid
import shutil
import asyncio
from pathlib import Path
from typing import Dict, Any, Optional
from datetime import datetime, timedelta

from fastapi import FastAPI, UploadFile, File, HTTPException, Depends, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from compressor import compress_document

# 应用配置
TEMP_DIR = Path(__file__).parent / "temp"
FRONTEND_DIR = Path(__file__).parent.parent / "frontend"
ACCOUNT_FILE = Path(__file__).parent.parent / "account.txt"
ALLOWED_EXTENSIONS = {".pdf", ".docx"}
MAX_FILE_SIZE = 200 * 1024 * 1024  # 200MB
TASK_EXPIRE_MINUTES = 30

# HTTP Basic Authentication
security = HTTPBasic()

# 账户存储
_accounts: Optional[Dict[str, str]] = None

# 确保临时目录存在
TEMP_DIR.mkdir(exist_ok=True)

# 任务存储
tasks: Dict[str, Dict[str, Any]] = {}


def load_accounts() -> Dict[str, str]:
    """从 account.txt 文件加载账户信息"""
    global _accounts
    
    if _accounts is not None:
        return _accounts
    
    _accounts = {}
    
    if not ACCOUNT_FILE.exists():
        raise FileNotFoundError(f"账户文件不存在: {ACCOUNT_FILE}")
    
    try:
        with open(ACCOUNT_FILE, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                
                parts = line.split(',', 1)
                if len(parts) == 2:
                    username = parts[0].strip()
                    password = parts[1].strip()
                    if username and password:
                        _accounts[username] = password
    except Exception as e:
        raise RuntimeError(f"读取账户文件失败: {e}")
    
    if not _accounts:
        raise ValueError("账户文件中没有有效的账户信息")
    
    return _accounts


def verify_credentials(credentials: HTTPBasicCredentials = Depends(security)) -> str:
    """验证用户凭证"""
    accounts = load_accounts()
    
    if credentials.username not in accounts:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
            headers={"WWW-Authenticate": "Basic"},
        )
    
    if accounts[credentials.username] != credentials.password:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
            headers={"WWW-Authenticate": "Basic"},
        )
    
    return credentials.username

# 创建 FastAPI 应用
app = FastAPI(
    title="文档压缩服务",
    description="支持 PDF 和 DOCX 文件的图片压缩",
    version="1.0.0"
)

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
async def upload_file(
    file: UploadFile = File(...),
    username: str = Depends(verify_credentials)
):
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


@app.get("/status/{task_id}")
async def get_status(
    task_id: str,
    username: str = Depends(verify_credentials)
):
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
async def download_file(
    task_id: str,
    level: str,
    username: str = Depends(verify_credentials)
):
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

