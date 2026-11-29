"""Current-user Windows task registration with fixed code and structured input."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


SCRIPT = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$payload = [Console]::In.ReadToEnd() | ConvertFrom-Json
$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
$hasher = [System.Security.Cryptography.SHA256]::Create()
$sidBytes = $hasher.ComputeHash([Text.Encoding]::UTF8.GetBytes($identity.User.Value))
$sidKey = ([BitConverter]::ToString($sidBytes)).Replace('-','').Substring(0,12)
$taskName = 'AIClientWorkbench-Backup-' + $payload.key + '-' + $sidKey
$marker = 'AIClientWorkbench local backup ' + $payload.key + '-' + $sidKey
$existing = Get-ScheduledTask -TaskPath '\' -ErrorAction Stop | Where-Object { $_.TaskName -ceq $taskName }
if ($existing -and $existing.Description -cne $marker) { throw 'TASK_OWNERSHIP' }
if ($payload.operation -eq 'remove') {
    if ($existing) { Unregister-ScheduledTask -TaskPath '\' -TaskName $taskName -Confirm:$false -ErrorAction Stop }
    @{state='REMOVED';task_name=$taskName} | ConvertTo-Json -Compress
    exit 0
}
if ($payload.operation -eq 'install') {
    $action = New-ScheduledTaskAction -Execute $payload.executable -Argument $payload.arguments -WorkingDirectory $payload.working_directory
    $when = [DateTime]::Today.Add([TimeSpan]::ParseExact($payload.at,'hh\:mm',[Globalization.CultureInfo]::InvariantCulture))
    $trigger = New-ScheduledTaskTrigger -Daily -At $when
    $principal = New-ScheduledTaskPrincipal -UserId $identity.User.Value -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -Hidden -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 5) -RestartCount 3 -RestartInterval (New-TimeSpan -Hours 1)
    Register-ScheduledTask -TaskPath '\' -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description $marker -Force -ErrorAction Stop | Out-Null
    $existing = Get-ScheduledTask -TaskPath '\' -TaskName $taskName -ErrorAction Stop
}
if (-not $existing) { @{state='MISSING';task_name=$taskName} | ConvertTo-Json -Compress; exit 0 }
$actions = @($existing.Actions)
$triggers = @($existing.Triggers)
$action = $actions | Select-Object -First 1
$trigger = $triggers | Select-Object -First 1
$principalId = $existing.Principal.UserId
try {
    if ($principalId -notlike 'S-1-*') { $principalId = ([System.Security.Principal.NTAccount]::new($principalId)).Translate([System.Security.Principal.SecurityIdentifier]).Value }
} catch { $principalId = '' }
$at = ''; $seconds = -1
try { $start = [DateTime]::Parse($trigger.StartBoundary, [Globalization.CultureInfo]::InvariantCulture); $at = $start.ToString('HH:mm'); $seconds = $start.Second } catch {}
$definition = @{
    action_count=$actions.Count;executable=[string]$action.Execute;arguments=[string]$action.Arguments;working_directory=[string]$action.WorkingDirectory
    trigger_count=$triggers.Count;trigger_class=[string]$trigger.CimClass.CimClassName;at=$at;seconds=$seconds;days_interval=[int]$trigger.DaysInterval
    trigger_enabled=[bool]$trigger.Enabled;start_date_allowed=($null -ne $start -and $start.Date -le [DateTime]::Today);end_boundary=[string]$trigger.EndBoundary;repetition_interval=[string]$trigger.Repetition.Interval;random_delay=[string]$trigger.RandomDelay
    current_user=($principalId -eq $identity.User.Value);logon_type=[int]$existing.Principal.LogonType;run_level=[int]$existing.Principal.RunLevel
    enabled=[bool]$existing.Settings.Enabled;hidden=[bool]$existing.Settings.Hidden;start_when_available=[bool]$existing.Settings.StartWhenAvailable
    disallow_batteries=[bool]$existing.Settings.DisallowStartIfOnBatteries;stop_on_batteries=[bool]$existing.Settings.StopIfGoingOnBatteries
    only_idle=[bool]$existing.Settings.RunOnlyIfIdle;only_network=[bool]$existing.Settings.RunOnlyIfNetworkAvailable;multiple_instances=[int]$existing.Settings.MultipleInstances
    execution_limit=[string]$existing.Settings.ExecutionTimeLimit;restart_count=[int]$existing.Settings.RestartCount;restart_interval=[string]$existing.Settings.RestartInterval
}
$info = Get-ScheduledTaskInfo -TaskPath '\' -TaskName $taskName -ErrorAction Stop
@{state='PRESENT';task_name=$taskName;last_result=[long]$info.LastTaskResult;task_status=[string]$existing.State;definition=$definition} | ConvertTo-Json -Depth 5 -Compress
'''


def definition_matches(definition, payload):
    if not isinstance(definition, dict):
        return False
    expected = {'action_count': 1, 'executable': payload['executable'], 'arguments': payload['arguments'],
        'working_directory': payload['working_directory'], 'trigger_count': 1,
        'trigger_class': 'MSFT_TaskDailyTrigger', 'at': payload['at'], 'seconds': 0,
        'days_interval': 1, 'trigger_enabled': True, 'start_date_allowed': True, 'end_boundary': '', 'current_user': True,
        'logon_type': 3, 'run_level': 0, 'enabled': True, 'hidden': True, 'start_when_available': True,
        'disallow_batteries': False, 'stop_on_batteries': False, 'only_idle': False,
        'only_network': False, 'multiple_instances': 2, 'restart_count': 3}
    if any(type(definition.get(key)) is not type(value) or definition[key] != value for key, value in expected.items()):
        return False
    # Task Scheduler may normalise zero/default durations differently.
    return (definition.get('repetition_interval') in ('', 'PT0S')
        and definition.get('random_delay') in ('', 'PT0S')
        and definition.get('execution_limit') in ('PT5H', 'PT18000S')
        and definition.get('restart_interval') in ('PT1H', 'PT60M', 'PT3600S'))


class WindowsBackupTask:
    def __init__(self, directory):
        self.directory = Path(directory).resolve()

    def payload(self, operation, at):
        if operation not in ('install', 'remove', 'inspect'):
            raise ValueError('无效的备份任务操作')
        if not isinstance(at, str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', at):
            raise ValueError('每日时间需为00:00至23:59')
        executable = Path(sys.executable).resolve()
        prefix = []
        if not getattr(sys, 'frozen', False):
            windowless = executable.with_name('pythonw.exe')
            if windowless.is_file():
                executable = windowless
            prefix = [str(Path(__file__).resolve().parent.parent / 'launcher.py')]
        return {'operation': operation, 'at': at,
                'key': hashlib.sha256(os.path.normcase(str(self.directory)).encode('utf8')).hexdigest()[:24],
                'executable': str(executable),
                'arguments': subprocess.list2cmdline(prefix + ['--backup-once', '--data-dir', str(self.directory)]),
                'working_directory': str(executable.parent)}

    def apply(self, operation, at):
        if os.name != 'nt':
            raise ValueError('Windows 备份任务仅支持 Windows')
        command = Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        payload = self.payload(operation, at)
        try:
            result = subprocess.run([str(command), '-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden', '-Command', SCRIPT],
                input=json.dumps(payload), capture_output=True, text=True,
                encoding='utf8', errors='replace', timeout=25, creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode:
                raise ValueError('Windows 任务设置失败，请检查当前用户的任务计划权限')
            value = json.loads(result.stdout.strip())
            if (not isinstance(value, dict) or value.get('state') not in ('PRESENT', 'REMOVED', 'MISSING')
                    or not isinstance(value.get('task_name'), str)
                    or not re.fullmatch('AIClientWorkbench-Backup-' + payload['key'] + '-[A-F0-9]{12}', value['task_name'])
                    or (operation == 'remove') != (value['state'] == 'REMOVED')):
                raise ValueError('Windows 任务没有返回有效状态')
            if value['state'] == 'PRESENT':
                if type(value.get('last_result')) is not int or not -(2 ** 31) <= value['last_result'] < 2 ** 32:
                    raise ValueError('Windows 任务没有返回有效状态')
                return {'state': 'REGISTERED' if definition_matches(value.get('definition'), payload) else 'STALE',
                    'task_name': value['task_name'], 'last_result': value['last_result'] & 0xffffffff,
                    'task_status': value.get('task_status') if value.get('task_status') in ('Ready', 'Running', 'Queued', 'Disabled', 'Unknown') else 'Unknown'}
            return {'state': value['state'], 'task_name': value['task_name']}
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
            raise ValueError('无法确认 Windows 任务状态，请检查系统任务计划服务后重新核对') from None
