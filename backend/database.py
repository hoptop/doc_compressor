"""
数据库模型和初始化
使用SQLite存储用户信息
"""

import sqlite3
import hashlib
from pathlib import Path
from typing import Optional

# 数据库文件路径
DB_PATH = Path(__file__).parent / "users.db"


def init_database():
    """初始化数据库，创建User表"""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    # 创建User表
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    
    conn.commit()
    conn.close()


def hash_password(password: str) -> str:
    """对密码进行哈希处理"""
    return hashlib.sha256(password.encode('utf-8')).hexdigest()


def verify_password(password: str, hashed: str) -> bool:
    """验证密码"""
    return hash_password(password) == hashed


def get_user(username: str) -> Optional[dict]:
    """根据用户名获取用户信息"""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    cursor.execute("SELECT username, password FROM users WHERE username = ?", (username,))
    row = cursor.fetchone()
    
    conn.close()
    
    if row:
        return {"username": row["username"], "password": row["password"]}
    return None


def create_user(username: str, password: str) -> bool:
    """创建新用户"""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    try:
        hashed_password = hash_password(password)
        cursor.execute(
            "INSERT INTO users (username, password) VALUES (?, ?)",
            (username, hashed_password)
        )
        conn.commit()
        conn.close()
        return True
    except sqlite3.IntegrityError:
        # 用户名已存在
        conn.close()
        return False
    except Exception as e:
        conn.close()
        raise e


def verify_user(username: str, password: str) -> bool:
    """验证用户凭证"""
    user = get_user(username)
    if not user:
        return False
    
    return verify_password(password, user["password"])


# 初始化数据库（在模块导入时执行）
init_database()

