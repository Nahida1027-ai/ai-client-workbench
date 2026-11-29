"""Verify full 100000-row CSV via the real authenticated streaming HTTP route."""
import csv
import http.client
import io
import json
from pathlib import Path
import sys
import threading
import time
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from app import VERSION
from app.store import Store
from app.service import Service
from app.server import LocalServer
from tests.mfa_client import complete_login
from tests.run_checks import source_digest
root=Path(__file__).resolve().parent.parent;fingerprint=source_digest(root);svc=Service(Store(root/'work/capacity-v05-data'));server=LocalServer(svc)
thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
try:
    connection=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=180)
    headers={'Origin':server.origin,'Content-Type':'application/json'}
    connection.request('POST','/api/login',json.dumps({'name':'capacity-owner','password':'capacity-test-password'}),headers)
    response=connection.getresponse();session=response.getheader('Set-Cookie').split(';')[0];login=json.loads(response.read());connection.close()
    proof={'cookie':session,'csrf':login['csrf']};login=complete_login(server,proof,login,'capacity-test-password');session=proof['cookie']
    headers.update(Cookie=session,**{'X-CSRF':login['csrf']})
    connection=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=180);started=time.perf_counter()
    connection.request('POST','/api/export/stream',json.dumps({'kind':'lead','password':'capacity-test-password'}),headers)
    response=connection.getresponse();assert response.status==200 and response.getheader('X-Export-Rows')=='100000'
    rows=csv.DictReader(io.TextIOWrapper(response,encoding='utf-8-sig',newline=''));ids=set();count=0
    for row in rows:
        assert row['id'] not in ids and row['source_id'];ids.add(row['id']);count+=1
    assert count==100000
    assert fingerprint==source_digest(root),'Source changed during measurement'
    connection.close();result={'version':VERSION,'source_sha256':fingerprint,'rows':count,'unique_ids':len(ids),'seconds':round(time.perf_counter()-started,3),'stream_completed':True,
        'scope':'真实本机HTTP分块CSV逐行解析；100000条合成线索，无一万条截断；不产生真实客户或平台调用'}
    (root/'work/export-v05.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps(result,ensure_ascii=True))
finally:server.shutdown();server.server_close();thread.join()
