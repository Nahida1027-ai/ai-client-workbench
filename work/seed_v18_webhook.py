"""Install a synthetic app binding only in the isolated v18 browser fixture."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))
from app.security import protect, unprotect
from app.store import now

folder = Path(sys.argv[1]).resolve()
account_id = sys.argv[2]
application_id = sys.argv[3]
if (folder.parent != root / 'work' or not folder.name.startswith(('v18-exe-', 'v18-dev-')) or
        not application_id.startswith('fixture-callback-')):
    raise ValueError('Expected an isolated v18 callback fixture')
with closing(sqlite3.connect((folder / 'workbench.sqlite3').as_uri() + '?mode=rw', uri=True, timeout=10)) as db, db:
    row = db.execute("SELECT payload,version FROM records WHERE id=? AND kind='account'", (account_id,)).fetchone()
    if not row:
        raise ValueError('Expected the synthetic account')
    account = json.loads(unprotect(row[0]))
    if (not account['name'].startswith('抖音回调验收-') or account['platform'] != '抖音' or
            account['business_line'] != '回调合成验收' or account['status'] != '仅登记'):
        raise ValueError('Expected the synthetic account')
    account.update(application_id=application_id, external_id='fixture-webhook-openid', scope='user_info',
                   status='已授权', expires_at='2099-01-01T00:00:00+00:00', grant_version=2)
    db.execute('UPDATE records SET payload=?,version=?,updated_at=? WHERE id=? AND version=?',
               (protect(json.dumps(account, ensure_ascii=False)), row[1] + 1, now(), account_id, row[1]))
    db.execute('INSERT INTO secrets VALUES (?,?)', ('token:' + account_id, protect(json.dumps({
        'client_key': application_id, 'open_id': 'fixture-webhook-openid', 'access_token': 'fixture-only', 'scope': 'user_info'}))))
