"""Synthetic SQL timing diagnostic; preserves real connection/commit semantics."""
import collections
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.store import Store
from app.service import Service
from app.server import worker_cycle
from tests.run_checks import source_digest

samples = collections.defaultdict(lambda: [0, 0.0])
original = sqlite3.connect


class TimedConnection(sqlite3.Connection):
    def execute(self, sql, parameters=()):
        start = time.perf_counter()
        try:
            return super().execute(sql, parameters)
        finally:
            key = ' '.join(sql.split())
            samples[key][0] += 1
            samples[key][1] += time.perf_counter() - start

    def commit(self):
        start = time.perf_counter()
        try:
            return super().commit()
        finally:
            samples['<commit>'][0] += 1
            samples['<commit>'][1] += time.perf_counter() - start


def connect(*args, **kwargs):
    return original(*args, **dict(kwargs, factory=TimedConnection))


with tempfile.TemporaryDirectory(prefix='v14-import-profile-', dir=ROOT/'work') as folder:
    assert Path(folder).resolve().parent == (ROOT/'work').resolve()
    svc = Service(Store(folder))
    owner = svc.create_user({'name':'profile-owner','password':'profile-test-password'})
    account = svc.save(owner,'account',{'name':'合成性能诊断','platform':'B站','business_line':'软件'})
    csv = 'external_id,content_text\n'+''.join(f'p-{i},测试客户咨询软件安装方式第{i}条\n' for i in range(200))
    job = svc.imports.preview(owner,{'account_id':account['id'],'basis':'纯合成诊断','text':csv})
    svc.imports.commit(owner,job['id'],job['version'])
    start = time.perf_counter()
    with patch('sqlite3.connect', connect):
        worker_cycle(svc)
    report = {'source_sha256':source_digest(ROOT), 'seconds':time.perf_counter()-start,
              'sql':[{'statement':sql,'count':v[0],'seconds':round(v[1],5)}
                     for sql,v in sorted(samples.items(), key=lambda item:-item[1][1])]}
    (ROOT/'work/import-sql-v14.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(dict(report,sql=report['sql'][:18]),ensure_ascii=False,indent=2))
