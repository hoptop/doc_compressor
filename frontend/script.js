/**
 * DocCompress - 前端交互逻辑
 */

// DOM 元素
const dropZone = document.getElementById('drop-zone');
const fileInput = document.getElementById('file-input');
const fileInfo = document.getElementById('file-info');
const fileName = document.getElementById('file-name');
const fileSize = document.getElementById('file-size');
const removeFile = document.getElementById('remove-file');
const uploadBtn = document.getElementById('upload-btn');

const uploadSection = document.getElementById('upload-section');
const processingSection = document.getElementById('processing-section');
const resultSection = document.getElementById('result-section');

const processingFilename = document.getElementById('processing-filename');
const progressFill = document.getElementById('progress-fill');
const progressText = document.getElementById('progress-text');

const resultOriginalName = document.getElementById('result-original-name');
const resultOriginalSize = document.getElementById('result-original-size');
const newFileBtn = document.getElementById('new-file-btn');

const errorToast = document.getElementById('error-toast');
const errorMessage = document.getElementById('error-message');

// 状态
let selectedFile = null;
let currentTaskId = null;
let statusPollInterval = null;

// 允许的文件类型
const ALLOWED_TYPES = ['.pdf', '.docx'];
const MAX_SIZE = 200 * 1024 * 1024; // 200MB

/**
 * 格式化文件大小
 */
function formatFileSize(bytes) {
    if (bytes === 0) return '0 B';
    const k = 1024;
    const sizes = ['B', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i];
}

/**
 * 显示错误提示
 */
function showError(message) {
    errorMessage.textContent = message;
    errorToast.classList.remove('hidden');
    errorToast.classList.add('show');
    
    setTimeout(() => {
        errorToast.classList.remove('show');
        setTimeout(() => {
            errorToast.classList.add('hidden');
        }, 300);
    }, 4000);
}

/**
 * 验证文件
 */
function validateFile(file) {
    if (!file) return false;
    
    const ext = '.' + file.name.split('.').pop().toLowerCase();
    
    if (!ALLOWED_TYPES.includes(ext)) {
        showError('不支持的文件类型。请上传 PDF 或 DOCX 文件。');
        return false;
    }
    
    if (file.size > MAX_SIZE) {
        showError('文件太大。最大支持 200MB。');
        return false;
    }
    
    return true;
}

/**
 * 处理文件选择
 */
function handleFileSelect(file) {
    if (!validateFile(file)) return;
    
    selectedFile = file;
    
    // 显示文件信息
    fileName.textContent = file.name;
    fileSize.textContent = formatFileSize(file.size);
    fileInfo.classList.remove('hidden');
    uploadBtn.classList.remove('hidden');
    dropZone.style.display = 'none';
}

/**
 * 移除已选文件
 */
function removeSelectedFile() {
    selectedFile = null;
    fileInput.value = '';
    fileInfo.classList.add('hidden');
    uploadBtn.classList.add('hidden');
    dropZone.style.display = 'block';
}

/**
 * 切换到处理状态
 */
function showProcessing(filename) {
    uploadSection.classList.add('hidden');
    processingSection.classList.remove('hidden');
    resultSection.classList.add('hidden');
    
    processingFilename.textContent = filename;
    progressFill.style.width = '0%';
    progressText.textContent = '准备中...';
}

/**
 * 更新进度
 */
function updateProgress(progress, status) {
    progressFill.style.width = progress + '%';
    
    if (status === 'pending') {
        progressText.textContent = '准备中...';
    } else if (status === 'processing') {
        progressText.textContent = `正在压缩... ${progress}%`;
    } else if (status === 'completed') {
        progressText.textContent = '压缩完成！';
    }
}

/**
 * 显示结果
 */
function showResults(data) {
    uploadSection.classList.add('hidden');
    processingSection.classList.add('hidden');
    resultSection.classList.remove('hidden');
    
    resultOriginalName.textContent = data.original_filename;
    resultOriginalSize.textContent = formatFileSize(data.original_size);
    
    // 更新各压缩级别的结果
    const levels = ['extreme', 'medium', 'basic'];
    levels.forEach(level => {
        const sizeEl = document.getElementById(`${level}-size`);
        const reductionEl = document.getElementById(`${level}-reduction`);
        const downloadBtn = document.querySelector(`.download-btn[data-level="${level}"]`);
        
        if (data.results && data.results[level]) {
            const result = data.results[level];
            sizeEl.textContent = formatFileSize(result.size);
            reductionEl.textContent = `减少 ${result.reduction}%`;
            downloadBtn.disabled = false;
        } else {
            sizeEl.textContent = '--';
            reductionEl.textContent = '不可用';
            downloadBtn.disabled = true;
        }
    });
}

/**
 * 重置界面
 */
function resetUI() {
    selectedFile = null;
    currentTaskId = null;
    fileInput.value = '';
    
    uploadSection.classList.remove('hidden');
    processingSection.classList.add('hidden');
    resultSection.classList.add('hidden');
    
    fileInfo.classList.add('hidden');
    uploadBtn.classList.add('hidden');
    dropZone.style.display = 'block';
    
    if (statusPollInterval) {
        clearInterval(statusPollInterval);
        statusPollInterval = null;
    }
}

/**
 * 上传文件
 */
async function uploadFile() {
    if (!selectedFile) return;
    
    const formData = new FormData();
    formData.append('file', selectedFile);
    
    showProcessing(selectedFile.name);
    
    try {
        const response = await fetch('/upload', {
            method: 'POST',
            body: formData
        });
        
        if (!response.ok) {
            const error = await response.json();
            throw new Error(error.detail || '上传失败');
        }
        
        const data = await response.json();
        currentTaskId = data.task_id;
        
        // 开始轮询状态
        pollStatus();
        
    } catch (error) {
        showError(error.message);
        resetUI();
    }
}

/**
 * 轮询任务状态
 */
function pollStatus() {
    if (!currentTaskId) return;
    
    statusPollInterval = setInterval(async () => {
        try {
            const response = await fetch(`/status/${currentTaskId}`);
            
            if (!response.ok) {
                throw new Error('获取状态失败');
            }
            
            const data = await response.json();
            
            updateProgress(data.progress, data.status);
            
            if (data.status === 'completed') {
                clearInterval(statusPollInterval);
                statusPollInterval = null;
                
                // 延迟显示结果以展示完成动画
                setTimeout(() => {
                    showResults(data);
                }, 500);
            } else if (data.status === 'error') {
                clearInterval(statusPollInterval);
                statusPollInterval = null;
                showError(data.error || '压缩过程中发生错误');
                resetUI();
            }
            
        } catch (error) {
            clearInterval(statusPollInterval);
            statusPollInterval = null;
            showError(error.message);
            resetUI();
        }
    }, 1000);
}

/**
 * 下载文件
 */
function downloadFile(level) {
    if (!currentTaskId) return;
    
    const link = document.createElement('a');
    link.href = `/download/${currentTaskId}/${level}`;
    link.download = '';
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
}

// 事件监听器

// 点击上传区域
dropZone.addEventListener('click', () => {
    fileInput.click();
});

// 文件输入变化
fileInput.addEventListener('change', (e) => {
    const file = e.target.files[0];
    if (file) {
        handleFileSelect(file);
    }
});

// 拖拽事件
dropZone.addEventListener('dragover', (e) => {
    e.preventDefault();
    dropZone.classList.add('drag-over');
});

dropZone.addEventListener('dragleave', (e) => {
    e.preventDefault();
    dropZone.classList.remove('drag-over');
});

dropZone.addEventListener('drop', (e) => {
    e.preventDefault();
    dropZone.classList.remove('drag-over');
    
    const file = e.dataTransfer.files[0];
    if (file) {
        handleFileSelect(file);
    }
});

// 移除文件按钮
removeFile.addEventListener('click', (e) => {
    e.stopPropagation();
    removeSelectedFile();
});

// 上传按钮
uploadBtn.addEventListener('click', uploadFile);

// 下载按钮
document.querySelectorAll('.download-btn').forEach(btn => {
    btn.addEventListener('click', () => {
        const level = btn.dataset.level;
        downloadFile(level);
    });
});

// 新文件按钮
newFileBtn.addEventListener('click', resetUI);

// 阻止拖拽到页面其他区域
document.addEventListener('dragover', (e) => {
    e.preventDefault();
});

document.addEventListener('drop', (e) => {
    e.preventDefault();
});

