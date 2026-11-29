from pathlib import Path
file=Path(__file__).resolve().parent.parent/'app/contracts.py'
text=file.read_text(encoding='utf8')
before="'password':S},['kind','password'],owner=True"
after="'password':S,'include_sensitive':B,'reason':S},['kind','password'],owner=True"
assert before in text
file.write_text(text.replace(before,after),encoding='utf8')
