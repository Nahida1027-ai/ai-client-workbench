"""Fixture authenticator: only reads a named, isolated UI-test database."""
import json
from pathlib import Path
import sqlite3
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import pyotp
from app.security import unprotect

root=Path(__file__).resolve().parent.parent;folder=Path(sys.argv[1]).resolve()
if folder.parent!=root/'work' or not folder.name.startswith(('v14-dev-','v14-exe-','v15-dev-','v15-exe-','v16-dev-','v16-exe-','v17-dev-','v17-exe-','v18-dev-','v18-exe-')) or not folder.is_dir():raise ValueError('Authenticator fixture requires an existing isolated test directory')
db=sqlite3.connect(folder/'workbench.sqlite3')
row=db.execute('SELECT m.secret,m.last_step,m.state FROM mfa_credentials m JOIN users u ON u.id=m.user_id WHERE u.name=?',(sys.argv[2],)).fetchone();db.close()
if not row or row[2]!='active':raise ValueError('Fixture user is not enrolled')
current=time.time();step=max(int(current//30),row[1]+1);wait=max(0,(step-1)*30-current+.1)
print(json.dumps({'wait_ms':int(wait*1000)+1,'code':pyotp.TOTP(unprotect(row[0])).at(step*30) if wait==0 else ''}))
