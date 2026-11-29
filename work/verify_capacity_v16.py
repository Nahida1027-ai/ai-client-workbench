"""Run capacity evidence sequentially, only after the matching build has finished."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time
root=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(root))
from app import VERSION
from tests.run_checks import source_digest

stages=[('import','capacity_v04.py','capacity-v04.json'),('baseline','capacity_v05.py','capacity-v05.json'),
    ('search','search_capacity_v12.py','search-v12.json'),('export','export_v05.py','export-v05.json'),
    ('recovery','recovery_capacity_v13.py','recovery-v13.json'),('recovery_counts','recovery_evidence_v13.py','recovery-v13.json')]


def valid(name,report,source):
    if report.get('version')!=VERSION or report.get('source_sha256')!=source:return False
    if name=='import':return report.get('created')==1000 and report.get('queued_ingestion_seconds',61)<=60
    if name=='baseline':return report.get('leads')==100000 and all(report['requests'][key]['p95_ms']<1000 for key in ('list','detail','search'))
    if name=='search':return report.get('passed') and set(report.get('requests',{}))=={'common','account_scope','older_rare','absent','next_page'} and all(r['count']==20 and r['p95_ms']<1000 for r in report['requests'].values())
    if name=='export':return report.get('rows')==100000 and report.get('unique_ids')==100000 and report.get('stream_completed')
    if name=='recovery':return report.get('passed') and report.get('backup_bytes',0)>512*1024*1024 and report.get('records',0)>=200000 and report.get('events',0)>=100000 and report.get('seconds',14400)<14400 and report.get('memory',{}).get('peak_working_bytes',512*1024*1024)<512*1024*1024
    return report.get('event_counts_verified_after_measurement') and report.get('current_security_snapshot_verified')


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--resume',action='store_true');options=parser.parse_args()
    source=source_digest(root);checks=json.loads((root/'work/test-results.json').read_text())
    if not checks['passed'] or checks['source_sha256']!=source:raise ValueError('Matching full regression must pass before capacity validation')
    summary={'version':VERSION,'source_sha256':source,'passed':False,'stages':[]}
    destination=root/'work/capacity-suite-v16.json'
    for name,script,filename in stages:
        current=root/'work'/filename
        try:previous=json.loads(current.read_text(encoding='utf8'))
        except (OSError,ValueError):previous={}
        reuse=options.resume and valid(name,previous,source)
        started=time.monotonic()
        if not reuse:
            print(json.dumps({'stage':name,'status':'running'}),flush=True)
            log=root/'work'/('capacity-v16-'+name+'.log')
            with log.open('w',encoding='utf8') as output:
                result=subprocess.run([sys.executable,str(root/'work'/script)],cwd=root,stdout=output,stderr=subprocess.STDOUT)
            code=result.returncode
        else:code=0
        try:report=json.loads(current.read_text(encoding='utf8'))
        except (OSError,ValueError):report={}
        passed=code==0 and valid(name,report,source) and source_digest(root)==source
        summary['stages'].append({'name':name,'passed':bool(passed),'reused':bool(reuse),'seconds':round(time.monotonic()-started,3)})
        destination.write_text(json.dumps(summary,indent=2),encoding='utf8')
        print(json.dumps(summary['stages'][-1]),flush=True)
        if not passed:return 1
    summary['passed']=True;destination.write_text(json.dumps(summary,indent=2),encoding='utf8')
    return 0


if __name__=='__main__':raise SystemExit(main())
