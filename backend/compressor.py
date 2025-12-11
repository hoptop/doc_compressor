"""
文档压缩模块 - 支持 PDF 和 DOCX 文件的图片压缩
"""

import io
import os
import zipfile
import tempfile
import shutil
from pathlib import Path
from typing import Literal

import fitz  # PyMuPDF
from PIL import Image
from docx import Document

# 压缩级别配置
COMPRESSION_LEVELS = {
    "extreme": {"quality": 30, "dpi": 72, "max_size": 800},
    "medium": {"quality": 60, "dpi": 120, "max_size": 1200},
    "basic": {"quality": 85, "dpi": 150, "max_size": 1600},
}

CompressionLevel = Literal["extreme", "medium", "basic"]


def compress_image(
    image_data: bytes,
    level: CompressionLevel,
    original_format: str = "JPEG"
) -> bytes:
    """
    压缩单张图片
    
    Args:
        image_data: 原始图片字节数据
        level: 压缩级别
        original_format: 原始图片格式
    
    Returns:
        压缩后的图片字节数据
    """
    config = COMPRESSION_LEVELS[level]
    
    try:
        img = Image.open(io.BytesIO(image_data))
    except Exception:
        # 如果无法打开图片，返回原始数据
        return image_data
    
    # 转换模式
    if img.mode in ("RGBA", "P"):
        # 保持透明度的图片使用 PNG
        output_format = "PNG"
        img = img.convert("RGBA")
    else:
        output_format = "JPEG"
        if img.mode != "RGB":
            img = img.convert("RGB")
    
    # 按最大尺寸缩放
    max_size = config["max_size"]
    if img.width > max_size or img.height > max_size:
        ratio = min(max_size / img.width, max_size / img.height)
        new_size = (int(img.width * ratio), int(img.height * ratio))
        img = img.resize(new_size, Image.Resampling.LANCZOS)
    
    # 保存压缩后的图片
    output = io.BytesIO()
    if output_format == "JPEG":
        img.save(output, format="JPEG", quality=config["quality"], optimize=True)
    else:
        img.save(output, format="PNG", optimize=True)
    
    return output.getvalue()


def compress_pdf(input_path: str, output_path: str, level: CompressionLevel) -> bool:
    """
    压缩 PDF 文件中的图片
    
    Args:
        input_path: 输入 PDF 文件路径
        output_path: 输出 PDF 文件路径
        level: 压缩级别
    
    Returns:
        是否成功
    """
    config = COMPRESSION_LEVELS[level]
    
    try:
        doc = fitz.open(input_path)
        
        # 收集所有需要处理的图片 xref（避免重复处理）
        processed_xrefs = set()
        
        for page_num in range(len(doc)):
            page = doc[page_num]
            image_list = page.get_images(full=True)
            
            for img in image_list:
                xref = img[0]
                
                # 避免重复处理同一图片
                if xref in processed_xrefs:
                    continue
                processed_xrefs.add(xref)
                
                try:
                    # 提取图片
                    base_image = doc.extract_image(xref)
                    if base_image is None:
                        continue
                    
                    image_bytes = base_image["image"]
                    
                    # 使用 Pillow 打开并压缩图片
                    try:
                        img_pil = Image.open(io.BytesIO(image_bytes))
                    except Exception:
                        continue
                    
                    # 转换为 RGB 模式
                    if img_pil.mode in ("RGBA", "P", "LA"):
                        # 有透明通道的转为 RGB（白色背景）
                        background = Image.new("RGB", img_pil.size, (255, 255, 255))
                        if img_pil.mode == "P":
                            img_pil = img_pil.convert("RGBA")
                        if img_pil.mode in ("RGBA", "LA"):
                            background.paste(img_pil, mask=img_pil.split()[-1])
                            img_pil = background
                        else:
                            img_pil = img_pil.convert("RGB")
                    elif img_pil.mode != "RGB":
                        img_pil = img_pil.convert("RGB")
                    
                    # 记录原始尺寸
                    orig_width, orig_height = img_pil.width, img_pil.height
                    
                    # 按配置缩放图片
                    max_size = config["max_size"]
                    if img_pil.width > max_size or img_pil.height > max_size:
                        ratio = min(max_size / img_pil.width, max_size / img_pil.height)
                        new_size = (int(img_pil.width * ratio), int(img_pil.height * ratio))
                        img_pil = img_pil.resize(new_size, Image.Resampling.LANCZOS)
                    
                    # 获取压缩后的实际尺寸
                    new_width, new_height = img_pil.width, img_pil.height
                    
                    # 压缩为 JPEG
                    output_buffer = io.BytesIO()
                    img_pil.save(output_buffer, format="JPEG", quality=config["quality"], optimize=True)
                    compressed_bytes = output_buffer.getvalue()
                    
                    # 只有在压缩后更小时才替换
                    if len(compressed_bytes) >= len(image_bytes):
                        continue
                    
                    # --- 使用 PyMuPDF 高层 API 替换图片 (方案 A) ---
                    try:
                        if hasattr(page, "replace_image"):
                            # 1.23+ API，可直接替换并自动更新元数据
                            page.replace_image(xref, stream=compressed_bytes)
                        else:
                            # 旧版本回退: 删除旧图 -> 插入新图
                            rects = page.get_image_rects(xref)
                            page.delete_image(xref)
                            for rect in rects:
                                page.insert_image(rect, stream=compressed_bytes, overlay=False)
                    except Exception as rep_err:
                        # 回退到低级接口 (极端情况)
                        try:
                            for key in ("DecodeParms", "SMask", "Mask"):
                                doc.xref_del_key(xref, key)
                            doc.xref_set_key(xref, "Filter", "/DCTDecode")
                            doc.xref_set_key(xref, "ColorSpace", "/DeviceRGB")
                            doc.xref_set_key(xref, "BitsPerComponent", "8")
                            doc.update_stream(xref, compressed_bytes)
                        except Exception:
                            print(f"replace_image failed and low-level fallback also failed: {rep_err}")
                            continue
                    # --- 结束替换 ---
                    
                except Exception as e:
                    print(f"Warning: Failed to compress image xref={xref}: {e}")
                    continue
        
        # 保存压缩后的 PDF（garbage=4 删除未使用的对象）
        doc.save(output_path, garbage=4, deflate=True, clean=True)
        doc.close()
        return True
        
    except Exception as e:
        print(f"PDF compression error: {e}")
        return False


def compress_docx(input_path: str, output_path: str, level: CompressionLevel) -> bool:
    """
    压缩 DOCX 文件中的图片
    
    Args:
        input_path: 输入 DOCX 文件路径
        output_path: 输出 DOCX 文件路径
        level: 压缩级别
    
    Returns:
        是否成功
    """
    try:
        # DOCX 是一个 ZIP 文件
        temp_dir = tempfile.mkdtemp()
        
        try:
            # 解压 DOCX
            with zipfile.ZipFile(input_path, 'r') as zip_ref:
                zip_ref.extractall(temp_dir)
            
            # 查找并压缩图片
            media_dir = os.path.join(temp_dir, 'word', 'media')
            if os.path.exists(media_dir):
                for filename in os.listdir(media_dir):
                    file_path = os.path.join(media_dir, filename)
                    
                    # 检查是否是图片文件
                    ext = os.path.splitext(filename)[1].lower()
                    if ext in ['.png', '.jpg', '.jpeg', '.gif', '.bmp', '.tiff']:
                        try:
                            with open(file_path, 'rb') as f:
                                image_data = f.read()
                            
                            # 压缩图片
                            compressed_data = compress_image(image_data, level, ext[1:].upper())
                            
                            # 写回压缩后的图片
                            with open(file_path, 'wb') as f:
                                f.write(compressed_data)
                                
                        except Exception:
                            # 跳过无法处理的图片
                            continue
            
            # 重新打包为 DOCX
            with zipfile.ZipFile(output_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
                for root, dirs, files in os.walk(temp_dir):
                    for file in files:
                        file_path = os.path.join(root, file)
                        arcname = os.path.relpath(file_path, temp_dir)
                        zipf.write(file_path, arcname)
            
            return True
            
        finally:
            # 清理临时目录
            shutil.rmtree(temp_dir, ignore_errors=True)
            
    except Exception as e:
        print(f"DOCX compression error: {e}")
        return False


def compress_document(
    input_path: str,
    output_dir: str,
    original_filename: str
) -> dict:
    """
    压缩文档，生成三个不同压缩级别的版本
    
    Args:
        input_path: 输入文件路径
        output_dir: 输出目录
        original_filename: 原始文件名
    
    Returns:
        包含三个压缩版本路径的字典
    """
    file_ext = os.path.splitext(original_filename)[1].lower()
    base_name = os.path.splitext(original_filename)[0]
    
    results = {}
    
    for level in ["extreme", "medium", "basic"]:
        output_filename = f"{base_name}_{level}{file_ext}"
        output_path = os.path.join(output_dir, output_filename)
        
        if file_ext == ".pdf":
            success = compress_pdf(input_path, output_path, level)
        elif file_ext == ".docx":
            success = compress_docx(input_path, output_path, level)
        else:
            success = False
        
        if success and os.path.exists(output_path):
            results[level] = {
                "path": output_path,
                "filename": output_filename,
                "size": os.path.getsize(output_path)
            }
        else:
            results[level] = None
    
    return results

