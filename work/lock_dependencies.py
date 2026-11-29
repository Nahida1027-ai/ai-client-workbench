"""Pin this Windows build environment to compatible PyPI wheel SHA256 values.

Metadata only: no installation. Abort rather than produce a partial lock.
"""
import argparse
import concurrent.futures
import importlib.metadata as metadata
import json
from pathlib import Path
import re
import struct
import sys
import sysconfig
import urllib.parse
import urllib.request
from packaging.tags import sys_tags
from packaging.utils import parse_wheel_filename

root=Path(__file__).resolve().parent.parent
tags={tag:index for index,tag in enumerate(sys_tags())}


def wheel(item):
    name,version=item
    url='https://pypi.org/pypi/'+urllib.parse.quote(name,safe='')+'/'+urllib.parse.quote(version,safe='')+'/json'
    request=urllib.request.Request(url,headers={'Accept':'application/json','User-Agent':'AIClientWorkbench-DependencyLock/0.14.0'})
    with urllib.request.urlopen(request,timeout=15) as response:info=json.load(response)
    if info['info']['version']!=version or any(not entry.get('withdrawn') for entry in info['vulnerabilities']):
        raise ValueError('Release has active advisories or mismatching metadata: '+name)
    candidates=[]
    for file in info['urls']:
        if file['packagetype']!='bdist_wheel' or file.get('yanked'):continue
        _,_,_,supported=parse_wheel_filename(file['filename'])
        rank=min((tags[tag] for tag in supported if tag in tags),default=None)
        digest=file['digests']['sha256']
        if rank is not None and re.fullmatch('[0-9a-f]{64}',digest):candidates.append((rank,file['filename'],digest))
    if not candidates:raise ValueError('No compatible non-yanked wheel: '+name)
    _,filename,digest=min(candidates)
    return {'name':name,'version':version,'wheel':filename,'sha256':digest,'endpoint':url}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--bootstrap',action='store_true');parser.add_argument('--check',action='store_true');options=parser.parse_args()
    if sys.platform!='win32' or sys.version_info[:2]!=(3,12) or struct.calcsize('P')!=8 or sysconfig.get_platform()!='win-amd64':raise ValueError('This lock targets Windows x64 Python3.12')
    if options.check:
        def pins(file,hashed):
            found={}
            for line in file.read_text(encoding='ascii').splitlines():
                if not line.strip() or line.startswith('#'):continue
                match=re.fullmatch(r'([A-Za-z0-9_.-]+)==([^\s]+)'+(r' --hash=sha256:([0-9a-f]{64})' if hashed else ''),line)
                if not match:raise ValueError('Invalid exact pin in '+file.name)
                key=re.sub(r'[-_.]+','-',match[1]).lower()
                if key in found:raise ValueError('Duplicate pin in '+file.name)
                found[key]=tuple(match.groups()[1:])
            return found
        locked=pins(root/'requirements-lock-win64.txt',True)
        for name,value in pins(root/'requirements.txt',False).items():
            if name not in locked or locked[name][0]!=value[0]:raise ValueError('Runtime requirement differs from release lock: '+name)
        bootstrap=pins(root/'requirements-bootstrap.txt',True)
        if set(bootstrap)!={'pip'} or bootstrap['pip']!=locked.get('pip'):raise ValueError('Bootstrap and release pip pins differ')
        installed={re.sub(r'[-_.]+','-',dist.metadata['Name']).lower():dist.version for dist in metadata.distributions()}
        if installed!={name:value[0] for name,value in locked.items()}:raise ValueError('Build environment differs from release lock; use a clean environment')
        print(json.dumps({'verified_packages':len(installed),'runtime_pins_match':True,'bootstrap_matches':True}))
        return
    packages=[('pip','26.2.2')] if options.bootstrap else sorted((dist.metadata['Name'],dist.version) for dist in metadata.distributions())
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:values=list(pool.map(wheel,packages))
    text='# Windows x64 / Python3.12; compatible wheels only, verified against PyPI SHA256.\n'
    text+='\n'.join(re.sub(r'[-_.]+','-',value['name']).lower()+'=='+value['version']+' --hash=sha256:'+value['sha256'] for value in values)+'\n'
    target=root/('requirements-bootstrap.txt' if options.bootstrap else 'requirements-lock-win64.txt')
    target.write_text(text,encoding='ascii')
    report=root/'work'/('bootstrap-wheel-v14.json' if options.bootstrap else 'locked-wheels-v14.json')
    report.write_text(json.dumps(values,indent=2),encoding='utf8')
    print(json.dumps({'file':target.name,'packages':len(values)}))


if __name__=='__main__':main()
