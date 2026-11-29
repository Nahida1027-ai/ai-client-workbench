"""Review final release contents without reading user data or exposing secrets."""
import hashlib
import json
from pathlib import Path
import zipfile
import argparse

root=Path(__file__).resolve().parent.parent
parser=argparse.ArgumentParser();parser.add_argument('--directory',required=True);args=parser.parse_args()
out=Path(args.directory).resolve()
assert out.parent in ((root/'work').resolve(),(root/'outputs').resolve()) and not out.is_symlink()
with zipfile.ZipFile(out/'AIClientWorkbench-source.zip') as archive:
    names=archive.namelist()
    allowed_work={'work/capacity_v04.py','work/capacity_v05.py','work/export_v05.py','work/search_capacity_v12.py','work/recovery_capacity_v13.py','work/recovery_evidence_v13.py','work/windows_backup_v17.py','work/dependency_audit.py','work/dependency_audit_v17.py','work/lock_dependencies.py','work/build_candidate.py','work/file_parsing_v17.py'}
    root_files={'launcher.py','README.md','build.ps1','requirements-build.txt','requirements.txt','requirements-bootstrap.txt','requirements-lock-win64.txt','.gitignore'}
    assert len(names)==len(set(names))
    assert all(name in root_files or name in allowed_work or name.startswith(('app/','tests/','docs/')) for name in names)
    assert not any(name.endswith(('.db','.sqlite','.sqlite3','.jsonl','.key')) or '__pycache__' in name or 'ready' in name for name in names)
    assert {'app/privacy.py','app/access.py','app/system_tasks.py','app/events.py','app/mfa.py','app/auth_gateway.py','app/web/auth.js','tests/test_mfa.py','tests/test_mfa_http.py','docs/MFA_SECURITY.md','app/web/events.js','tests/test_events.py','app/web/privacy.js','tests/test_privacy.py','tests/test_system_tasks.py','docs/PRD.md'}<=set(names)
    assert archive.testzip() is None
    assert {'app/assignments.py','app/web/assignments.js','tests/test_assignments.py','tests/test_assignments_http.py','docs/ASSIGNMENTS.md'}<=set(names)
    assert {'app/leadops.py','app/web/leadops.js','tests/test_leadops.py','tests/test_leadops_http.py','docs/LEAD_OPERATIONS.md'}<=set(names)
    assert {'tests/test_search_readiness.py','docs/SEARCH_PERFORMANCE.md','work/search_capacity_v12.py'}<=set(names)
    assert {'app/restore_stage.py','app/web/recovery.js','tests/test_recovery_stream.py','tests/recovery_crash_worker.py','docs/BACKUP_RECOVERY.md','work/recovery_capacity_v13.py','work/recovery_evidence_v13.py'}<=set(names)
    assert {'app/backup_plan.py','app/windows_backup.py','app/web/backup_plan.js','tests/test_backup_plan.py','tests/test_backup_plan_http.py','tests/test_windows_backup.py','docs/AUTO_BACKUP.md','work/windows_backup_v17.py'}<=set(names)
    assert {'requirements-bootstrap.txt','requirements-lock-win64.txt','work/dependency_audit.py','work/dependency_audit_v17.py','work/lock_dependencies.py','docs/DEPENDENCIES.md'}<=set(names)
    assert {'app/file_extract.py','app/file_parsing.py','app/file_worker.py','app/file_protocol.py','app/windows_job.py','tests/test_file_parsing.py','tests/test_file_parsing_http.py','tests/file_worker_fixture.py','tests/job_parent_fixture.py','docs/FILE_PROCESSING.md','work/build_candidate.py','work/file_parsing_v17.py'}<=set(names)
    assert {'app/scoring.py','app/freshness.py','tests/test_freshness.py','tests/test_score_regrade.py','app/scoring_rules.py','app/web/scoring.js','tests/test_scoring.py','tests/test_scoring_rules.py','tests/test_scoring_http.py','docs/SCORING.md','docs/DOUYIN_APPLICATION.md'}<=set(names)
    for name in names:assert archive.read(name)==(root/name).read_bytes(),name
spec=json.loads((out/'openapi.json').read_text(encoding='utf8'))
assert len(spec['paths'])==79 and {'/api/backup-plan','/api/backup-plan/check','/api/backups/restore-stream','/api/leads/bulk','/api/leads/assignees','/api/scoring-policy/regrade'}<=set(spec['paths'])
digest=hashlib.sha256((out/'AIClientWorkbench.exe').read_bytes()).hexdigest().upper()
ui=json.loads((root/'work/ui-release-v17-results.json').read_text(encoding='utf8'))
assert ui['passed'] and len(ui['results'])==16 and all(r['passed'] for r in ui['results']) and ui['exe_sha256']==digest
assert (out/'SHA256SUMS.txt').read_text().split()[0]==digest
dependencies=json.loads((out/'依赖核对.json').read_text(encoding='utf8'))
assert dependencies['passed'] and dependencies['exe_sha256']==digest and dependencies['unknown']==0 and dependencies['active_advisory_entries']==0
for name in ('实现状态.md','使用说明.md','API接口说明.md','测试报告.md','评分规则说明.md'):
    assert '0.17.0' in (out/name).read_text(encoding='utf8'),name
expected={'AIClientWorkbench.exe','AIClientWorkbench-source.zip','openapi.json','SHA256SUMS.txt','依赖核对.json','实现状态.md','使用说明.md','API接口说明.md','双重验证说明.md','会话分派说明.md','线索批量操作说明.md','搜索性能说明.md','备份恢复说明.md','自动备份说明.md','依赖核对说明.md','测试报告.md','文件处理说明.md','业务配置草案.md','评分规则说明.md','抖音接入准备.md'}
assert {p.name for p in out.iterdir()}==expected and all(p.is_file() and not p.is_symlink() for p in out.iterdir())
print(json.dumps({'files':len(names),'paths':len(spec['paths']),'ui_suites':len(ui['results']),
                  'exe_bytes':(out/'AIClientWorkbench.exe').stat().st_size,'sha256':digest}))
