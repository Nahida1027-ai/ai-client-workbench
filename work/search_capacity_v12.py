"""Varied search workloads through real authenticated HTTP on the named synthetic fixture."""
import concurrent.futures
import http.client
import json
from pathlib import Path
import statistics
import sys
import threading
import time
from urllib.parse import urlencode
root=Path(__file__).resolve().parent.parent;sys.path.insert(0,str(root))
from app import VERSION
from app.store import Store
from app.service import Service
from app.server import LocalServer
from tests.mfa_client import complete_login
from tests.run_checks import source_digest

folder=root/'work/capacity-v05-data'
if not folder.is_dir():raise ValueError('Run the named synthetic capacity fixture first')
svc=Service(Store(folder));fingerprint=source_digest(root)
with svc.store.connect() as db:
    assert db.execute("SELECT count(*) FROM records WHERE kind='lead'").fetchone()[0]==100000
    accounts=[r[0] for r in db.execute("SELECT id FROM records WHERE kind='account' ORDER BY id")];assert len(accounts)==10
server=LocalServer(svc);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
def request(path,cookie='',payload=None):
    conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=60)
    conn.request('POST' if payload is not None else 'GET',path,json.dumps(payload) if payload is not None else None,
      {'Origin':server.origin,'Content-Type':'application/json','Cookie':cookie})
    response=conn.getresponse();status=response.status;session=response.getheader('Set-Cookie','').split(';')[0];body=json.loads(response.read());conn.close()
    return status,body,session
def page(cookie,**params):
    status,value,_=request('/api/records-page/lead?'+urlencode(dict(limit=30,**params)),cookie)
    assert status==200 and value['search_ready'],(status,value)
    return value
def exercise(index):
    cookie=cookies[index];durations={key:[] for key in ('common','account_scope','older_rare','absent','next_page')}
    cases=list(durations);cases=cases[index%len(cases):]+cases[:index%len(cases)]
    for _ in range(2):
        for case in cases:
            before=None
            if case=='next_page':before=page(cookie,q='上海 软件')
            started=time.perf_counter()
            if case=='common':result=page(cookie,q='上海 软件');assert len(result['items'])==30
            elif case=='account_scope':
                result=page(cookie,q='上海 软件',account_id=accounts[index]);assert len(result['items'])==30 and all(r['account_id']==accounts[index] for r in result['items'])
            elif case=='older_rare':
                result=page(cookie,q='cap-17，此内容');assert [r['name'] for r in result['items']]==['合成客户17'] and not result['has_more']
            elif case=='absent':result=page(cookie,q='不存在的合成检索标记XYZNEVER');assert not result['items'] and not result['has_more']
            else:
                result=page(cookie,q='上海 软件',cursor=before['next_cursor']);assert len(result['items'])==30
                assert not ({r['id'] for r in before['items']}&{r['id'] for r in result['items']})
            durations[case].append(time.perf_counter()-started)
    return durations
try:
    cookies=[]
    for name in ['capacity-owner']+[f'capacity-user-{i}' for i in range(9)]:
        status,value,cookie=request('/api/login',payload={'name':name,'password':'capacity-test-password'});assert status==200
        session={'cookie':cookie,'csrf':value['csrf']};complete_login(server,session,value,'capacity-test-password');cookies.append(session['cookie'])
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:results=list(pool.map(exercise,range(10)))
    report={'version':VERSION,'source_sha256':fingerprint,'leads':100000,'concurrent_staff':10,'requests':{},'platform_calls':0,'measured_requests':100,'next_page_preparation_requests':20,
      'scope':'十万条合成线索、真实MFA/HTTP；高频词、账号筛选、第一页之外唯一旧记录、无结果及后续翻页各20次；另20次为翻页准备。不代表所有搜索词、繁忙后台或真实平台时延。'}
    for case in results[0]:
        values=sorted(v for r in results for v in r[case]);report['requests'][case]={'count':len(values),'p50_ms':round(statistics.median(values)*1000,2),
          'p95_ms':round(values[int((len(values)-1)*.95)]*1000,2),'max_ms':round(max(values)*1000,2)}
    report['passed']=all(value['p95_ms']<1000 for value in report['requests'].values()) and fingerprint==source_digest(root)
    (root/'work/search-v12.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps(report,ensure_ascii=True))
    assert report['passed'],report
finally:server.shutdown();server.server_close();thread.join()
