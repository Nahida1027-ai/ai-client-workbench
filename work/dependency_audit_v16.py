"""Read-only release dependency inventory and known-advisory check against PyPI.

No installation, upgrades, customer data, account credentials or platform calls.
This checks installed Python distributions, not the whole EXE supply chain.
"""
import argparse
import concurrent.futures
import datetime as dt
import hashlib
import importlib.metadata as metadata
import json
from pathlib import Path
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

root=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(root))
from app import VERSION
from tests.run_checks import source_digest


def inventory():
    values=[]
    for distribution in metadata.distributions():
        name=distribution.metadata['Name']
        values.append({'name':name,'version':distribution.version,
            'license_expression':distribution.metadata.get('License-Expression',''),
            'declared_license':distribution.metadata.get('License',''),
            'purl':'pkg:pypi/'+re.sub(r'[-_.]+','-',name).lower()+'@'+distribution.version})
    return sorted(values,key=lambda item:item['name'].lower())


def fingerprint(values):
    return hashlib.sha256(json.dumps(values,sort_keys=True,ensure_ascii=True).encode()).hexdigest()


def inputs_digest():
    files=('requirements.txt','requirements-build.txt','requirements-bootstrap.txt','requirements-lock-win64.txt','build.ps1','work/build_candidate.py','launcher.py')
    return {name:hashlib.sha256((root/name).read_bytes()).hexdigest() if (root/name).is_file() else None for name in files}


def inspect(item):
    endpoint='https://pypi.org/pypi/'+urllib.parse.quote(item['name'],safe='')+'/'+urllib.parse.quote(item['version'],safe='')+'/json'
    request=urllib.request.Request(endpoint,headers={'Accept':'application/json','User-Agent':'AIClientWorkbench-ReleaseAudit/'+VERSION})
    result=dict(item,endpoint=endpoint,checked=False,advisories=[])
    try:
        with urllib.request.urlopen(request,timeout=15) as response:
            payload=json.load(response)
        if payload['info']['version']!=item['version'] or not isinstance(payload.get('vulnerabilities'),list):
            raise ValueError('Unexpected metadata')
        result['checked']=True
        result['advisories']=[{key:entry.get(key) for key in ('id','aliases','summary','fixed_in','link')}
            for entry in payload['vulnerabilities'] if not entry.get('withdrawn')]
        result['withdrawn_count']=sum(bool(entry.get('withdrawn')) for entry in payload['vulnerabilities'])
    except Exception as exc:
        result['error']=type(exc).__name__
        if isinstance(exc,urllib.error.HTTPError):result['http_status']=exc.code
    return result


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--release',action='store_true');parser.add_argument('--candidate',action='store_true');options=parser.parse_args()
    packages=inventory();before=fingerprint(packages);source=source_digest(root);inputs=inputs_digest()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(inspect,packages))
    report={'version':VERSION,'checked_at':dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
        'source_sha256':source,'dependencies_sha256':before,'dependencies_unchanged':before==fingerprint(inventory()),
        'build_inputs_sha256':inputs,'build_inputs_unchanged':inputs==inputs_digest(),
        'source_unchanged':source==source_digest(root),'python_version':sys.version.split()[0],
        'provider':'https://docs.pypi.org/api/json/','packages':results,'total':len(results),
        'unknown':sum(not value['checked'] for value in results),
        'affected_distributions':sum(bool(value['advisories']) for value in results),
        'active_advisory_entries':sum(len(value['advisories']) for value in results),
        'scope':'Installed Python distributions including build tools; published active advisories at checked_at only. Not binary/OS/file malware/static-analysis or full security review.'}
    if options.release:
        exe=root/('work/candidate/AIClientWorkbench.exe' if options.candidate else 'outputs/AIClientWorkbench.exe')
        report['exe_sha256']=hashlib.sha256(exe.read_bytes()).hexdigest().upper()
    report['passed']=not report['unknown'] and not report['active_advisory_entries'] and report['dependencies_unchanged'] and report['source_unchanged'] and report['build_inputs_unchanged'] and all(inputs.values())
    target=root/'work'/(('dependency-audit-v16.json' if options.candidate else 'dependency-audit-v14.json') if options.release else 'security-v14-preflight.json')
    target.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({key:report[key] for key in ('total','unknown','affected_distributions','active_advisory_entries','passed')}))
    for item in results:
        if item['advisories'] or not item['checked']:
            print(json.dumps({key:item.get(key) for key in ('name','version','advisories','error','http_status')},ensure_ascii=False))
    return 0 if report['passed'] else 1


if __name__=='__main__':raise SystemExit(main())
