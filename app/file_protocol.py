"""Bounded, content-only protocol for local document extraction."""
MAX_FILE = 5 * 1024 * 1024
MAX_REQUEST = 8 * 1024 * 1024
MAX_RESPONSE = 4 * 1024 * 1024
MAX_CHARACTERS = 600000
WALL_SECONDS = 30
PROCESS_MEMORY = 256 * 1024 * 1024
JOB_MEMORY = 384 * 1024 * 1024
ERRORS = frozenset((
    '文件编码无效', '知识文件需在1字节至5MB之间',
    '文本需使用UTF-8或GB18030编码', '文件包含二进制数据，不能作为文本导入',
    '文档展开尺寸过大', 'Word正文过大', '不支持含实体声明的文档',
    '不是有效的DOCX文档', '文件内容与PDF类型不符',
    '请先在本机解密PDF，再导入', '每次最多导入50页PDF',
    'PDF页面内容流过大', 'PDF正文超过60万字符',
    'PDF没有足够可提取文字，扫描件需先执行OCR',
    'PDF解析失败，请转换为纯文本或DOCX', '仅支持 TXT、Markdown、DOCX 和文字型PDF',
    '提取正文为空或超过60万字符', '文件无法解析，请检查格式或转换为纯文本',
))


def read_limited(stream,limit):
    parts=[];size=0
    while size<=limit:
        block=stream.read(min(65536,limit+1-size))
        if not block:break
        parts.append(block);size+=len(block)
    return b''.join(parts)


def write_all(stream,data):
    view=memoryview(data)
    while view:
        size=stream.write(view[:65536])
        if not size:raise OSError('Worker pipe closed')
        view=view[size:]
