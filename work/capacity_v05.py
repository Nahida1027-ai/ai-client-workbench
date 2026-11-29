"""100k source + 100k lead HTTP capacity fixture, isolated from user data."""
import concurrent.futures
import datetime as dt
import http.client
import json
from pathlib import Path
import statistics
import sys
import threading
import time
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from app import VERSION
from app.store import Store,now
from app.service import Service
from app.server import LocalServer
from tests.mfa_client import complete_login
from tests.run_checks import source_digest

root=Path(__file__).resolve().parent.parent;fingerprint=source_digest(root)
data=root/'work/capacity-v05-data'
store=Store(data);svc=Service(store)
if not svc.users():
    owner=svc.create_user({'name':'capacity-owner','password':'capacity-test-password'})
    accounts=[svc.save(owner,'account',{'name':f'容量测试账号{i}','platform':'B站' if i%2 else '抖音','business_line':'软件'}) for i in range(10)]
    for i in range(9):svc.create_user({'name':f'capacity-user-{i}','password':'capacity-test-password','role':'运营','accounts':[a['id'] for a in accounts]},owner)
owner=svc.current_user(svc.users()[0]['id']);accounts=svc.list(owner,'account')
with store.connect() as db:existing=db.execute("SELECT count(*) FROM records WHERE kind='lead'").fetchone()[0]
started=time.perf_counter()
for batch in range(existing,100000,1000):
    with store.lock,store.connect() as db:
        for i in range(batch,min(batch+1000,100000)):
            account=accounts[i%10]['id'];content=f'合成客户{i}在上海咨询软件安装方式、交付流程和服务范围，需要明确的产品说明后再作决定。测试编号cap-{i}，此内容不来自任何真实用户。'
            source=store.put('source',{'author_name':f'合成客户{i}','author_id':f'fixture-user-{i}','external_id':f'fixture-{i}',
                'source_type':'主动咨询记录','content_text':content,'collection_basis':'纯合成容量测试','collected_at':now()},account,db=db)
            lead=store.put('lead',{'source_id':source['id'],'name':source['author_name'],'identity':source['author_id'],'summary':content,
                'status':'已确认' if i%10==0 else '待复核','grade':'A' if i%3==0 else 'B','score':80 if i%3==0 else 60,
                'analysis_mode':'合成容量夹具，非质量评测','owner':'测试运营','confirmed_at':now() if i%10==0 else ''},account,db=db)
            db.execute('INSERT INTO dedup VALUES (?,?)',('lead:'+source['id'],lead['id']))
    print(json.dumps({'generated_leads':min(batch+1000,100000),'seconds':round(time.perf_counter()-started,1)}),flush=True)

reindexed=0;index_started=time.perf_counter()
while True:
    count=store.query.rebuild(limit=5000)
    if not count:break
    reindexed+=count
    if reindexed%5000<count:print(json.dumps({'reindexed':reindexed,'seconds':round(time.perf_counter()-index_started,1)}),flush=True)
print(json.dumps({'index_ready':True,'reindexed':reindexed,'seconds':round(time.perf_counter()-index_started,1)}),flush=True)
server=LocalServer(svc);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
def request(path,cookie='',payload=None):
    connection=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=60)
    headers={'Host':f'127.0.0.1:{server.server_port}','Origin':server.origin,'Content-Type':'application/json','Cookie':cookie}
    connection.request('POST' if payload is not None else 'GET',path,json.dumps(payload).encode() if payload is not None else None,headers)
    response=connection.getresponse();body=response.read();session=response.getheader('Set-Cookie','').split(';')[0];status=response.status;connection.close()
    return status,json.loads(body),session
cookies=[]
for name in ['capacity-owner']+[f'capacity-user-{i}' for i in range(9)]:
    status,result,cookie=request('/api/login',payload={'name':name,'password':'capacity-test-password'});assert status==200
    session={'cookie':cookie,'csrf':result['csrf']};complete_login(server,session,result,'capacity-test-password')
    cookies.append(session['cookie'])
def exercise(index):
    durations={'list':[],'detail':[],'search':[]};cookie=cookies[index]
    for attempt in range(12):
        start=time.perf_counter();status,page,_=request('/api/records-page/lead?limit=30',cookie);durations['list'].append(time.perf_counter()-start)
        assert status==200 and page['total']==100000 and len(page['items'])==30,(status,page)
        target=page['items'][attempt%30]['id'];start=time.perf_counter();status,record,_=request('/api/record?id='+target,cookie);durations['detail'].append(time.perf_counter()-start)
        assert status==200 and record['id']==target
        if attempt%3==0:
            start=time.perf_counter();status,found,_=request('/api/records-page/lead?limit=30&q=%E4%B8%8A%E6%B5%B7%20%E8%BD%AF%E4%BB%B6',cookie);durations['search'].append(time.perf_counter()-start)
            assert status==200 and len(found['items'])==30,(status,found)
    return durations
try:
    for _ in range(2):request('/api/records-page/lead?limit=30',cookies[0])
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:results=list(pool.map(exercise,range(10)))
    assert fingerprint==source_digest(root),'Source changed during measurement'
    report={'version':VERSION,'source_sha256':fingerprint,'sources':100000,'leads':100000,'concurrent_staff':10,'requests':{},'database_bytes':store.path.stat().st_size,'platform_calls':0,
            'scope':'纯合成资料，经过实际本机HTTP、登录会话及账号权限；列表/详情各120请求，搜索40请求；未调用平台或模型；不证明业务质量、长期可用性或真实平台时延'}
    for kind in ('list','detail','search'):
        values=sorted(value for result in results for value in result[kind]);p95=values[int((len(values)-1)*.95)]
        report['requests'][kind]={'count':len(values),'p50_ms':round(statistics.median(values)*1000,2),'p95_ms':round(p95*1000,2),'max_ms':round(max(values)*1000,2)}
    (root/'work/capacity-v05.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(report,ensure_ascii=True),flush=True)
    assert all(report['requests'][key]['p95_ms']<1000 for key in ('list','detail','search')),report
finally:server.shutdown();server.server_close();thread.join()
