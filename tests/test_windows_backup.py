import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from app.windows_backup import WindowsBackupTask, SCRIPT


class WindowsBackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.driver=WindowsBackupTask(Path(self.tmp.name)/'客户资料 $() ` & 备份')
        self.payload=self.driver.payload('inspect','03:00')
        self.name='AIClientWorkbench-Backup-'+self.payload['key']+'-ABCDEF123456'

    def response(self,**changes):
        definition={'action_count':1,'executable':self.payload['executable'],'arguments':self.payload['arguments'],
            'working_directory':self.payload['working_directory'],'trigger_count':1,'trigger_class':'MSFT_TaskDailyTrigger',
            'at':'03:00','seconds':0,'days_interval':1,'trigger_enabled':True,'start_date_allowed':True,'end_boundary':'','current_user':True,
            'logon_type':3,'run_level':0,'enabled':True,'hidden':True,'start_when_available':True,
            'disallow_batteries':False,'stop_on_batteries':False,'only_idle':False,'only_network':False,
            'multiple_instances':2,'restart_count':3,'repetition_interval':'','random_delay':'PT0S',
            'execution_limit':'PT5H','restart_interval':'PT1H'}
        definition.update(changes)
        return dict(state='PRESENT',task_name=self.name,last_result=0,task_status='Ready',definition=definition)

    def apply(self,value):
        with patch('app.windows_backup.subprocess.run',return_value=SimpleNamespace(returncode=0,stdout=json.dumps(value))):
            return self.driver.apply('inspect','03:00')

    def test_paths_remain_structured_input_and_fixed_script(self):
        with patch('app.windows_backup.subprocess.run',return_value=SimpleNamespace(returncode=0,stdout=json.dumps({'state':'MISSING','task_name':self.name}))) as run:
            self.driver.apply('inspect','03:00')
        args,options=run.call_args
        self.assertEqual(args[0][-1],SCRIPT)
        self.assertNotIn(str(self.driver.directory),SCRIPT)
        self.assertNotIn('shell',options)
        payload=json.loads(options['input'])
        self.assertEqual(payload['arguments'],subprocess.list2cmdline([str(Path(__file__).resolve().parent.parent/'launcher.py'),'--backup-once','--data-dir',str(self.driver.directory)]))
        self.assertEqual(options['creationflags'],subprocess.CREATE_NO_WINDOW)
        self.assertEqual(options['timeout'],25)

    def test_frozen_action_uses_own_executable_without_launcher(self):
        with patch.object(sys,'frozen',True,create=True),patch.object(sys,'executable',str(Path(self.tmp.name)/'程序 空格.exe')):
            payload=self.driver.payload('install','23:59')
        self.assertEqual(payload['executable'],str(Path(self.tmp.name)/'程序 空格.exe'))
        self.assertEqual(payload['arguments'],subprocess.list2cmdline(['--backup-once','--data-dir',str(self.driver.directory)]))
        for operation,at in [('evil','03:00'),('install','24:00'),('inspect','03:00;evil')]:
            with self.assertRaises(ValueError):self.driver.payload(operation,at)

    def test_expected_definition_is_confirmed_without_exposing_it(self):
        result=self.apply(self.response())
        self.assertEqual(result['state'],'REGISTERED')
        self.assertEqual(result['last_result'],0)
        self.assertNotIn('definition',result)
        self.assertNotIn(str(self.driver.directory),json.dumps(result))

    def test_changed_trigger_principal_action_or_conditions_are_stale(self):
        changes=[{'action_count':2},{'executable':'other.exe'},{'arguments':'--other'},{'working_directory':'other'},
            {'trigger_count':2},{'trigger_class':'MSFT_TaskWeeklyTrigger'},{'at':'04:00'},{'seconds':10},
            {'days_interval':2},{'trigger_enabled':False},{'start_date_allowed':False},{'end_boundary':'2026-11-03T03:00:00'},
            {'current_user':False},{'logon_type':1},{'run_level':1},{'enabled':False},{'only_idle':True},
            {'only_network':True},{'disallow_batteries':True},{'start_when_available':False},
            {'execution_limit':'PT1M'},{'restart_count':0},{'random_delay':'PT1H'},{'repetition_interval':'PT5M'},
            {'enabled':1}]
        for change in changes:
            with self.subTest(change=change):self.assertEqual(self.apply(self.response(**change))['state'],'STALE')

    def test_malformed_or_unrelated_output_cannot_confirm_a_task(self):
        for value in ([],{},dict(state='PRESENT',task_name='unrelated'),dict(state='REMOVED',task_name=self.name),
                dict(self.response(),last_result=True),dict(self.response(),last_result='0')):
            with self.subTest(value=type(value).__name__),self.assertRaises(ValueError):self.apply(value)
        for result in (SimpleNamespace(returncode=0,stdout='PRIVATE_OS_TEXT'),SimpleNamespace(returncode=1,stdout='PRIVATE_OS_TEXT')):
            with patch('app.windows_backup.subprocess.run',return_value=result),self.assertRaises(ValueError) as error:
                self.driver.apply('inspect','03:00')
            self.assertNotIn('PRIVATE_OS_TEXT',str(error.exception))
        with patch('app.windows_backup.subprocess.run',side_effect=subprocess.TimeoutExpired('PRIVATE_OS_TEXT',25)),self.assertRaises(ValueError) as error:
            self.driver.apply('inspect','03:00')
        self.assertNotIn('PRIVATE_OS_TEXT',str(error.exception))
