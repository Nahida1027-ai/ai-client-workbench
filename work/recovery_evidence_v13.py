"""Read-only count verification after a measured run; does not alter measured timings."""
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import sys
root=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(root))
from app import VERSION
from tests.run_checks import source_digest

def counts(db):
    return {'total':db.execute('SELECT count(*) FROM events').fetchone()[0],
      'completed':db.execute("SELECT count(*) FROM events WHERE status='DONE'").fetchone()[0],
      'completed_sources':db.execute("SELECT count(*) FROM events WHERE status='DONE' AND type='source.ingested.v1'").fetchone()[0],
      'completed_source_metadata':db.execute("SELECT count(*) FROM event_meta m JOIN events e ON e.id=m.event_id WHERE e.status='DONE' AND e.type='source.ingested.v1'").fetchone()[0]}

def record_counts(db):
    return dict(db.execute("SELECT kind,count(*) FROM records WHERE kind IN ('source','lead') GROUP BY kind"))

def verify(report):
    assert report['passed'] and report['version']==VERSION and report['source_sha256']==source_digest(root)
    folder=root/'work/recovery-v13-data'
    with closing(sqlite3.connect((folder/'workbench.sqlite3').as_uri()+'?mode=ro',uri=True)) as current:
        assert current.execute('SELECT count(*) FROM records').fetchone()[0]==report['records']
        name,detail=current.execute("SELECT target,detail FROM audit WHERE action='backup.restored' ORDER BY id DESC LIMIT 1").fetchone()
        assert re.fullmatch(r'backup_\d{8}_\d{6}_[0-9a-f]{6}\.sqlite3',name)
        restored=counts(current);restored_records=record_counts(current)
        rollback=re.search(r'rollback (backup_\d{8}_\d{6}_[0-9a-f]{6}\.sqlite3)',detail).group(1)
        previous=folder/'backups'/rollback
        assert not previous.is_symlink() and previous.resolve().parent==(folder/'backups').resolve()
        current.execute('ATTACH DATABASE ? AS previous',(previous.as_uri()+'?mode=ro',))
        # These are current-state snapshots, never customer bodies or logged secrets.
        for table,columns in [('users','*'),('member_permissions','*'),('system_grants','*'),('mfa_credentials','user_id,secret,state,last_step'),('mfa_recovery','*'),('mfa_limits','*')]:
            for left,right in [('main','previous'),('previous','main')]:
                assert not current.execute('SELECT '+columns+' FROM '+left+'.'+table+' EXCEPT SELECT '+columns+' FROM '+right+'.'+table).fetchone(),table
        assert not current.execute('SELECT 1 FROM main.mfa_credentials c JOIN previous.mfa_credentials p ON p.user_id=c.user_id WHERE c.epoch=p.epoch').fetchone()
        assert not current.execute("SELECT * FROM previous.quota_usage WHERE status IN ('ACCEPTED','UNKNOWN') EXCEPT SELECT * FROM main.quota_usage").fetchone()
        assert not current.execute("SELECT * FROM previous.settings WHERE key LIKE '%_budget' EXCEPT SELECT * FROM main.settings").fetchone()
    source=folder/'backups'/name
    assert not source.is_symlink() and source.resolve().parent==(folder/'backups').resolve() and source.stat().st_size==report['backup_bytes']
    with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as db:backup=counts(db);backup_records=record_counts(db)
    assert restored['total']==report['events'] and backup['completed_sources']>=100000
    assert backup['completed_sources']==backup['completed_source_metadata']
    assert restored['completed_sources']==restored['completed_source_metadata']
    assert 0<restored['completed_sources']<=backup['completed_sources']
    report.update(backup_name=name,event_counts={'backup':backup,'restored':restored},record_counts={'backup':backup_records,'restored':restored_records},event_counts_verified_after_measurement=True,current_security_snapshot_verified=True)
    return report

if __name__=='__main__':
    path=root/'work/recovery-v13.json';report=verify(json.loads(path.read_text(encoding='utf8')))
    path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({'passed':True,'event_counts':report['event_counts']}))
