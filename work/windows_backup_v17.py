"""Isolated real Windows task exercise. Always removes only its owned fixture task."""
from pathlib import Path
import argparse
import hashlib
import json
import subprocess
import sys
import time
root=Path(__file__).resolve().parent.parent;sys.path.insert(0,str(root))
from app.store import Store
from app.service import Service
from app.windows_backup import WindowsBackupTask
from app import VERSION
from tests.run_checks import source_digest

parser=argparse.ArgumentParser();parser.add_argument('--exe',action='store_true');parser.add_argument('--candidate',action='store_true');options=parser.parse_args()
if options.candidate and not options.exe:raise ValueError('Candidate exercise requires --exe')
exe=root/('work/candidate/AIClientWorkbench.exe' if options.candidate else 'outputs/AIClientWorkbench.exe')
if options.exe:
    assert exe.is_file()
    # Exercise the actual frozen backup entry point, with a synthetic database
    # and a task definition produced by the same driver used in the application.
    sys.frozen=True;sys.executable=str(exe)
fixture_name=('v17-exe-' if options.candidate else 'v14-exe-' if options.exe else 'v14-dev-')+'backup-task-中文 目录 $() `-data'
folder=(root/'work'/fixture_name).resolve()
assert folder.parent==(root/'work').resolve() and folder.name==fixture_name
svc=Service(Store(folder));driver=svc.backup_plan.driver
before=driver.apply('inspect','03:00')
if before['state']!='MISSING':raise ValueError('The isolated fixture task already exists; inspect before continuing')
owner=svc.authenticate('task-fixture','task-fixture-password') if svc.users() else svc.create_user({'name':'task-fixture','password':'task-fixture-password'})
plan=svc.backup_plan.state()[0]
script=r'''
$ErrorActionPreference='Stop'
$payload=[Console]::In.ReadToEnd()|ConvertFrom-Json
if($payload.name -notmatch '^AIClientWorkbench-Backup-[a-f0-9]{24}-[A-F0-9]{12}$'){throw 'Unexpected task name'}
$task=Get-ScheduledTask -TaskPath '\' -TaskName $payload.name -ErrorAction Stop
$marker='AIClientWorkbench local backup '+$payload.name.Substring('AIClientWorkbench-Backup-'.Length)
if($task.Description -cne $marker -or $task.Actions.Count -ne 1 -or $task.Actions[0].Execute -cne $payload.executable -or $task.Actions[0].Arguments -cne $payload.arguments){throw 'Unexpected task ownership or action'}
Start-ScheduledTask -TaskPath '\' -TaskName $payload.name
'''
report={'version':VERSION,'source_sha256':source_digest(root),'mode':'exe' if options.exe else 'source',
    'exe_sha256':hashlib.sha256(exe.read_bytes()).hexdigest().upper() if options.exe else '',
    'registered':False,'completed':False,'removed':False,'changed_trigger_detected':False}
try:
    result=svc.backup_plan.configure(owner,dict(plan,enabled=True,mode='windows',password='task-fixture-password'))
    report['state']=result['plan']['task_state']
    assert result['plan']['task_state']=='REGISTERED',result['health']['issues']
    report['registered']=True;payload=driver.payload('inspect','03:00');payload['name']=result['plan']['task_name']
    change_script=script.replace('Start-ScheduledTask -TaskPath',"$changed=New-ScheduledTaskTrigger -Daily -At ([DateTime]::Today.AddHours(4).AddMinutes(1))\nSet-ScheduledTask -Trigger $changed -TaskPath").replace('-TaskName $payload.name\n','-TaskName $payload.name | Out-Null\n')
    subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-WindowStyle','Hidden','-Command',change_script],input=json.dumps(payload),text=True,capture_output=True,check=True,timeout=20,creationflags=subprocess.CREATE_NO_WINDOW)
    report['changed_trigger_detected']=driver.apply('inspect','03:00')['state']=='STALE'
    assert report['changed_trigger_detected'],'Modified trigger was incorrectly confirmed'
    assert driver.apply('install','03:00')['state']=='REGISTERED'
    subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-WindowStyle','Hidden','-Command',script],input=json.dumps(payload),text=True,capture_output=True,check=True,timeout=20,creationflags=subprocess.CREATE_NO_WINDOW)
    deadline=time.monotonic()+60
    while time.monotonic()<deadline:
        status=svc.backup_plan.status(owner)
        run=next((r for r in status['runs'] if r['plan_revision']==result['plan']['revision'] and r['trigger']=='windows' and r['status']=='SUCCEEDED'),None)
        if run:
            report['completed']=True;report['bytes']=run['bytes'];break
        time.sleep(.5)
    assert report['completed'],'Windows task did not complete a backup in the fixture'
finally:
    try:
        current=svc.backup_plan.state()[0]
        svc.backup_plan.configure(owner,dict(current,enabled=False,password='task-fixture-password'))
    finally:
        # Even an earlier cleanup failure must not leave this recurring task installed.
        driver.apply('remove','03:00')
        report['removed']=driver.apply('inspect','03:00')['state']=='MISSING'
        report['source_unchanged']=report['source_sha256']==source_digest(root)
        target='windows-backup-v17-exe.json' if options.candidate else 'windows-backup-v14-exe.json' if options.exe else 'windows-backup-v14.json'
        (root/'work'/target).write_text(json.dumps(report,indent=2),encoding='utf8')
        print(json.dumps(report))
