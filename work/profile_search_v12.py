"""Read-only query profiling on the named synthetic 100k fixture, never user data."""
import cProfile
from contextlib import contextmanager
import io
from pathlib import Path
import pstats
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from app.store import Store
from app.service import Service

root=Path(__file__).resolve().parent.parent;folder=root/'work/capacity-v05-data'
if not folder.is_dir():raise ValueError('Synthetic capacity fixture is required')
svc=Service(Store(folder));owner=next(u for u in svc.users() if u['name']=='capacity-owner');owner=svc.current_user(owner['id'])
connect=svc.store.connect
class Proxy:
    def __init__(self,db):self.db=db
    def execute(self,sql,parameters=()):
        started=time.perf_counter();cursor=self.db.execute(sql,parameters)
        print({'sql':sql[:120],'execute_seconds':round(time.perf_counter()-started,4)})
        if 'blind_search MATCH' in sql:print('search plan',[tuple(r) for r in self.db.execute('EXPLAIN QUERY PLAN '+sql,parameters)])
        return cursor
    def __getattr__(self,key):return getattr(self.db,key)
@contextmanager
def measured():
    with connect() as db:yield Proxy(db)
svc.store.connect=measured
profile=cProfile.Profile();profile.enable();result=svc.records.page(owner,'lead',query=sys.argv[1] if len(sys.argv)>1 else '上海 软件');profile.disable()
stream=io.StringIO();pstats.Stats(profile,stream=stream).sort_stats('cumulative').print_stats(16)
print(stream.getvalue());print({'items':len(result['items']),'scanned':result.get('scanned')})
sql="SELECT count(*) FROM records r WHERE r.kind=? AND NOT EXISTS (SELECT 1 FROM record_index ready INDEXED BY ix_index_readiness WHERE ready.record_id=r.id AND ready.version=r.version AND ready.search_version=1)"
with svc.store.connect() as db:
    print('readiness query plan',[tuple(row) for row in db.execute('EXPLAIN QUERY PLAN '+sql,('lead',))])
    for _ in range(3):
        start=time.perf_counter();count=db.execute(sql,('lead',)).fetchone()[0];print({'pending':count,'seconds':round(time.perf_counter()-start,4)})
