"""Synthetic local 1000-row ingestion measurement; no real platform calls."""
import json
from pathlib import Path
import sys
import tempfile
import time
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from app import VERSION
from app.store import Store
from app.service import Service
from app.server import worker_cycle
from tests.run_checks import source_digest
root=Path(__file__).resolve().parent.parent;fingerprint=source_digest(root)

with tempfile.TemporaryDirectory(prefix='capacity-',dir=Path(__file__).parent) as folder:
    svc=Service(Store(folder));owner=svc.create_user({'name':'capacity-owner','password':'capacity-test-password'})
    account=svc.save(owner,'account',{'name':'合成容量测试账号','platform':'B站','business_line':'软件'})
    text='external_id,content_text\n'+''.join(f'capacity-{i},测试客户咨询软件安装方式第{i}条\n' for i in range(1000))
    started=time.perf_counter();job=svc.imports.preview(owner,{'account_id':account['id'],'basis':'纯合成测试资料','text':text})
    preview=time.perf_counter()-started;svc.imports.commit(owner,job['id'],job['version']);cycles=0
    while time.perf_counter()-started<60:
        time.sleep(2);worker_cycle(svc);cycles+=1;result=svc.imports.get(owner,job['id'])
        if result['status']=='COMPLETED':break
    elapsed=time.perf_counter()-started;assert result['status']=='COMPLETED' and result['created']==1000,result
    assert fingerprint==source_digest(root),'Source changed during measurement'
    report={'version':VERSION,'source_sha256':fingerprint,'rows':1000,'created':result['created'],'preview_seconds':round(preview,3),'queued_ingestion_seconds':round(elapsed,3),'worker_cycles':cycles,
       'scope':'单机合成资料；实际2秒后台调度，包含每轮最多20条规则分析；不包含1000条全部评分完成，不是十万条容量验收'}
    (Path(__file__).parent/'capacity-v04.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps(report,ensure_ascii=False))
