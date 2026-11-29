"""Run meaningful tests and bind the report to the source files actually checked."""
import hashlib
import json
from pathlib import Path
import sys
import unittest


def source_digest(root):
    digest=hashlib.sha256()
    files=[]
    for folder in ('app','tests'):
        files.extend(p for p in (root/folder).rglob('*') if p.is_file() and p.suffix in ('.py','.js','.css','.html') and '__pycache__' not in p.parts)
    for file in sorted(files):
        digest.update(file.relative_to(root).as_posix().encode());digest.update(file.read_bytes())
    return digest.hexdigest()


if __name__=='__main__':
    root=Path(__file__).resolve().parent.parent
    sys.path.insert(0,str(root));before=source_digest(root)
    result=unittest.TextTestRunner(verbosity=2).run(unittest.TestLoader().discover(str(root/'tests')))
    report={'tests':result.testsRun,'passed':result.wasSuccessful(),'errors':len(result.errors),'failures':len(result.failures),
            'source_sha256':source_digest(root)}
    if report['source_sha256']!=before:report['passed']=False
    target=root/'work/test-results.json';target.parent.mkdir(exist_ok=True);target.write_text(json.dumps(report,indent=2),encoding='utf8')
    sys.exit(0 if report['passed'] else 1)
