"""Bind an unpublished EXE to matching full checks and locked build inputs."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
root=Path(__file__).resolve().parent.parent;sys.path.insert(0,str(root))
from app import VERSION
from tests.run_checks import source_digest
from dependency_audit import inputs_digest,inventory,fingerprint

parser=argparse.ArgumentParser();parser.add_argument('--tested-source',required=True);args=parser.parse_args()
checks=json.loads((root/'work/test-results.json').read_text(encoding='utf8'))
assert checks['passed'] and checks['source_sha256']==source_digest(root)==args.tested_source
exe=root/'work/candidate/AIClientWorkbench.exe';assert exe.is_file() and not exe.is_symlink()
report={'version':VERSION,'source_sha256':checks['source_sha256'],'exe_sha256':hashlib.sha256(exe.read_bytes()).hexdigest().upper(),
    'exe_bytes':exe.stat().st_size,'tests':checks['tests'],'build_inputs_sha256':inputs_digest(),'dependencies_sha256':fingerprint(inventory())}
(root/'work/build-candidate.json').write_text(json.dumps(report,indent=2),encoding='utf8')
print(json.dumps(report))
