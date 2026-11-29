from pathlib import Path
root=Path(__file__).resolve().parent.parent
guide=(root/'outputs/使用说明.md').read_text(encoding='utf8')
notes=(root/'docs/V04_NOTES.md').read_text(encoding='utf8').split('\n',1)[1]
if '## 自定义CSV与后台导入' not in guide:guide+='\n'+notes
(root/'docs/USER_GUIDE.md').write_text(guide,encoding='utf8')
