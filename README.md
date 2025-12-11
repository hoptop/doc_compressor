# DocCompress - 智能文档压缩服务

一个在线文档压缩网站，支持 PDF 和 Word (DOCX) 文件的图片压缩，提供三种压缩级别供选择。

## 功能特点

- **支持多种格式**: PDF 和 DOCX 文件
- **三种压缩级别**:
  - 极致 (Extreme): 质量 30%, 最小文件体积
  - 适中 (Medium): 质量 60%, 平衡质量与体积
  - 基础 (Basic): 质量 85%, 保持较好画质
- **拖拽上传**: 支持拖拽或点击上传文件
- **实时进度**: 显示压缩处理进度
- **即时下载**: 压缩完成后可下载三个不同版本

## 技术栈

- **后端**: FastAPI + Python
- **前端**: 原生 HTML/CSS/JavaScript
- **文档处理**: PyMuPDF, python-docx, Pillow

## 快速开始

### 1. 安装依赖

```bash
cd backend
pip install -r requirements.txt
```

### 2. 启动服务

```bash
cd backend
python main.py
```

或使用 uvicorn:

```bash
cd backend
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

### 3. 访问网站

打开浏览器访问: http://localhost:8000

## 项目结构

```
doc_compressor/
├── backend/
│   ├── main.py              # FastAPI 主应用
│   ├── compressor.py        # 压缩逻辑模块
│   ├── requirements.txt     # Python 依赖
│   └── temp/                # 临时文件目录
├── frontend/
│   ├── index.html           # 主页面
│   ├── style.css            # 样式文件
│   └── script.js            # 交互逻辑
└── README.md
```

## API 接口

| 方法 | 端点 | 描述 |
|------|------|------|
| POST | `/upload` | 上传文件，返回任务 ID |
| GET | `/status/{task_id}` | 获取压缩任务状态 |
| GET | `/download/{task_id}/{level}` | 下载压缩文件 |

### 压缩级别

- `extreme`: 极致压缩
- `medium`: 适中压缩
- `basic`: 基础压缩

## 配置说明

在 `main.py` 中可以调整以下配置:

```python
MAX_FILE_SIZE = 200 * 1024 * 1024  # 最大文件大小 (200MB)
TASK_EXPIRE_MINUTES = 30         # 任务过期时间 (30分钟)
```

在 `compressor.py` 中可以调整压缩参数:

```python
COMPRESSION_LEVELS = {
    "extreme": {"quality": 30, "dpi": 72, "max_size": 800},
    "medium": {"quality": 60, "dpi": 120, "max_size": 1200},
    "basic": {"quality": 85, "dpi": 150, "max_size": 1600},
}
```

## 注意事项

- 上传的文件会在压缩完成后保留 30 分钟
- 最大支持 200MB 的文件上传
- 仅支持 `.pdf` 和 `.docx` 格式

## 许可证

MIT License

