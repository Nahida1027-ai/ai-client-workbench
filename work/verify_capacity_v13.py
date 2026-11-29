"""Run final capacity evidence sequentially; no parallel load or silent retries."""
import json
from pathlib import Path
import subprocess
import sys
root=Path(__file__).resolve().parent.parent
scripts=('capacity_v04.py','capacity_v05.py','search_capacity_v12.py','export_v05.py','recovery_capacity_v13.py')
results=[]
for script in scripts:
    print(json.dumps({'started':script}),flush=True)
    with (root/'work'/('final-v13-'+script+'.log')).open('w',encoding='utf8') as log:
        result=subprocess.run([sys.executable,str(root/'work'/script)],cwd=root,stdout=log,stderr=subprocess.STDOUT,timeout=3600)
    results.append({'script':script,'exit_code':result.returncode})
    print(json.dumps(results[-1]),flush=True)
    if result.returncode:raise SystemExit(result.returncode)
print(json.dumps({'passed':True,'results':results}),flush=True)
