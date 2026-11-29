"""Actual frozen-worker preflight; only synthetic documents and owned fixture files."""
import base64
import hashlib
import io
import json
from pathlib import Path
import sys
from unittest.mock import patch
import zipfile
root=Path(__file__).resolve().parent.parent;sys.path.insert(0,str(root))
from app import VERSION
from app.file_parsing import extract_file
from tests.run_checks import source_digest
from pypdf import PdfWriter
from pypdf.generic import NameObject,DictionaryObject,DecodedStreamObject

exe=root/'work/candidate/AIClientWorkbench.exe'
assert exe.is_file()
before=source_digest(root);digest=hashlib.sha256(exe.read_bytes()).hexdigest().upper()
folder=root/'work/v15-parser-fixtures';folder.mkdir(exist_ok=True)
assert not folder.is_symlink() and folder.resolve().parent==(root/'work').resolve()

def pdf(text=None,pages=1):
    writer=PdfWriter()
    for _ in range(pages):
        page=writer.add_blank_page(width=300,height=300)
        if text:
            font=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
            page[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):writer._add_object(font)})})
            stream=DecodedStreamObject();stream.set_data(b'BT /F1 12 Tf 20 250 Td ('+text.encode()+b') Tj ET')
            page[NameObject('/Contents')]=writer._add_object(stream)
    data=io.BytesIO();writer.write(data);return data.getvalue()

doc=io.BytesIO()
with zipfile.ZipFile(doc,'w') as archive:
    archive.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>独立进程中的安装手册正文</w:t></w:r></w:p></w:body></w:document>')
fixtures={'worker.txt':'独立进程提取文字与安装资料'.encode(),'worker.md':'# 安装手册\n由独立进程提取。'.encode(),
    'worker.docx':doc.getvalue(),'worker.pdf':pdf('Software install instructions for customers'), 'blank.pdf':pdf(pages=8)}
for name,body in fixtures.items():
    path=folder/name;assert not path.is_symlink() and path.resolve().parent==folder.resolve();path.write_bytes(body)
report={'version':VERSION,'source_sha256':before,'exe_sha256':digest,'scope':'Preflight of actual frozen worker from source parent in frozen-launch mode; not complete EXE UI acceptance.','formats':[]}
with patch.object(sys,'frozen',True,create=True),patch.object(sys,'executable',str(exe)):
    for name in ('worker.txt','worker.md','worker.docx','worker.pdf'):
        result=extract_file(name,base64.b64encode(fixtures[name]).decode())
        assert result['sha256']==hashlib.sha256(fixtures[name]).hexdigest() and result['characters']>0
        report['formats'].append(name.split('.')[-1])
    text='安装说明😀\n'*30000
    result=extract_file('中文 $() ` 文件.txt',base64.b64encode(text.encode()).decode())
    assert result['text']==text.strip();report['large_roundtrip_characters']=result['characters']
    try:extract_file('blank.pdf',base64.b64encode(fixtures['blank.pdf']).decode())
    except ValueError as error:assert 'OCR' in str(error);report['multi_page_blank_rejected']=True
    else:raise AssertionError('Blank PDF was treated as text')
report['passed']=before==source_digest(root) and digest==hashlib.sha256(exe.read_bytes()).hexdigest().upper()
(root/'work/file-parsing-v16-exe.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
print(json.dumps(report,ensure_ascii=False));assert report['passed']
