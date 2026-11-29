"""Worker-only format parsers; never imported by the business process."""
import base64
import hashlib
import io
from pathlib import PurePath
import zipfile
import xml.etree.ElementTree as ET


def extract_file(filename,encoded):
    try:data=base64.b64decode(encoded,validate=True)
    except Exception:raise ValueError('文件编码无效') from None
    if not data or len(data)>5*1024*1024:raise ValueError('知识文件需在1字节至5MB之间')
    suffix=PurePath(filename).suffix.lower()
    if suffix in ('.txt','.md'):
        try:text=data.decode('utf-8-sig')
        except UnicodeDecodeError:
            try:text=data.decode('gb18030')
            except UnicodeDecodeError:raise ValueError('文本需使用UTF-8或GB18030编码') from None
        if '\x00' in text:raise ValueError('文件包含二进制数据，不能作为文本导入')
    elif suffix=='.docx':
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                entries=archive.infolist()
                if len(entries)>2000 or sum(e.file_size for e in entries)>25*1024*1024:
                    raise ValueError('文档展开尺寸过大')
                item=archive.getinfo('word/document.xml')
                if item.file_size>3*1024*1024:raise ValueError('Word正文过大')
                xml=archive.read(item)
                declarations=xml.replace(b'\x00',b'').upper()
                if b'<!DOCTYPE' in declarations or b'<!ENTITY' in declarations:raise ValueError('不支持含实体声明的文档')
                root=ET.fromstring(xml)
                ns='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
                paragraphs=[''.join(n.text or '' for n in p.iter(ns+'t')) for p in root.iter(ns+'p')]
                text='\n'.join(paragraphs)
        except (zipfile.BadZipFile,KeyError,ET.ParseError):raise ValueError('不是有效的DOCX文档') from None
    elif suffix=='.pdf':
        if not data.startswith(b'%PDF-'):raise ValueError('文件内容与PDF类型不符')
        from pypdf import PdfReader,Configuration
        Configuration.zlib_maximum_output_length=8*1024*1024
        try:
            reader=PdfReader(io.BytesIO(data),strict=True)
            if reader.is_encrypted:raise ValueError('请先在本机解密PDF，再导入')
            if len(reader.pages)>50:raise ValueError('每次最多导入50页PDF')
            parts=[];stream_bytes=0;characters=0;useful=0
            for i,page in enumerate(reader.pages):
                contents=page.get_contents()
                content_size=len(contents.get_data()) if contents else 0
                stream_bytes+=content_size
                if content_size>2*1024*1024 or stream_bytes>8*1024*1024:raise ValueError('PDF页面内容流过大')
                page_text=page.extract_text() or ''
                characters+=len(page_text)
                useful+=len(page_text.strip())
                if characters>600000:raise ValueError('PDF正文超过60万字符')
                parts.append(f'第{i+1}页\n'+page_text)
            text='\n\n'.join(parts)
            if useful<20:raise ValueError('PDF没有足够可提取文字，扫描件需先执行OCR')
        except ValueError:raise
        except Exception:raise ValueError('PDF解析失败，请转换为纯文本或DOCX') from None
    else:raise ValueError('仅支持 TXT、Markdown、DOCX 和文字型PDF')
    text=text.strip()
    if not text or len(text)>600000:raise ValueError('提取正文为空或超过60万字符')
    return {'text':text,'filename':PurePath(filename).name,'sha256':hashlib.sha256(data).hexdigest(),'characters':len(text)}

