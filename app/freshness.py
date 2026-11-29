"""Refresh the time component of existing scores using retained source versions."""

import datetime as dt
import json

from .scoring import fingerprint
from .scoring_rules import ENGINE_VERSION, freshness_points, grade_for_score


STATE_KEY = 'daily_score_freshness'
BUSINESS_TZ = dt.timezone(dt.timedelta(hours=8))


def _updated_score(lead, source, at):
    components = lead.get('components')
    if not isinstance(components, dict) or set(components) != {'D', 'I', 'F', 'T', 'B', 'N'}:
        return None
    if any(type(points) is not int for points in components.values()):
        return None
    engine = lead.get('engine_version')
    if engine not in ('legacy-1.0', ENGINE_VERSION):
        return None

    points, missing_time = freshness_points(source.get('occurred_at'), at)
    if points == components['T']:
        return None
    components = dict(components, T=points)
    missing = [field for field in lead.get('missing_fields', []) if field not in ('occurred_at', 'valid_occurred_at')]
    if missing_time:
        missing.append(missing_time)

    candidate = not lead.get('negative')
    cap_a = False
    if engine == ENGINE_VERSION:
        candidate = lead.get('intent_category') in ('inquiry', 'question')
        quoted = any(signal.get('category') == 'N' for signal in lead.get('signals', []))
        cap_a = not lead.get('matched_terms') or 'commercial_intent' in missing or quoted
    if lead.get('analysis_mode', '').startswith('远程AI提取'):
        cap_a = cap_a or lead.get('is_author_own_need') is not True or bool(lead.get('risk_flags'))

    score = sum(components[key] for key in ('D', 'I', 'F', 'T', 'B')) - components['N']
    score = max(0, min(100, score)) if candidate else 0
    grade = grade_for_score(score)
    if grade == 'A' and cap_a:
        grade = 'B'
    stamp = at.astimezone(dt.timezone.utc).isoformat(timespec='seconds')
    history = {'at': stamp, 'score': score, 'mode': lead['analysis_mode'], 'rule_revision': lead['rule_revision'],
               'rule_version': lead['rule_version'], 'components': components, 'model_version': lead.get('model_version', ''),
               'refresh_reason': '每日新鲜度更新'}
    return dict(lead, score=score, grade=grade, components=components, evaluated_at=stamp, missing_fields=missing,
                refresh_reason='每日新鲜度更新', score_history=lead.get('score_history', [])[-19:] + [history])


def _refresh_lead(service, db, row, at):
    account_id = row['account_id']
    if not service.systems.grant(account_id, 'source.analyze', db)['enabled']:
        return False
    lead = service.store.get(row['id'], db)
    policy = lead.get('policy_snapshot')
    source_version = lead.get('source_version')
    if not isinstance(policy, dict) or type(source_version) is not int or fingerprint(policy) != lead.get('policy_sha256'):
        return False
    try:
        previous = dt.datetime.fromisoformat(lead['evaluated_at'])
        if previous.utcoffset() is None or previous > at:
            return False
    except (KeyError, ValueError, TypeError):
        return False
    source_row = db.execute("SELECT * FROM records WHERE id=? AND kind='source' AND account_id=? AND version=?",
                            (lead.get('source_id'), account_id, source_version)).fetchone()
    if not source_row:
        return False
    source = service.store._decode(source_row)
    actor = service.systems.issue('source.analyze', account_id, source['id'])
    service.systems.resource(actor, source)
    updated = _updated_score(lead, source, at)
    if updated is None:
        return False
    saved = service.store.put('lead', updated, account_id, lead['id'], lead['version'], db)
    service.scoring.record(db, saved, source)
    service.store.log(actor, 'lead.freshness_refreshed', lead['id'], db=db)
    return True


def refresh_daily(service, at=None, limit=50):
    """Process a bounded page and commit progress with its effects."""
    at = at or dt.datetime.now(dt.timezone.utc)
    if not isinstance(at, dt.datetime) or at.utcoffset() is None:
        raise ValueError('刷新时间必须带时区')
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('每批刷新数量必须为1至100')
    day = at.astimezone(BUSINESS_TZ).date().isoformat()
    with service.store.lock, service.store.connect() as db, service.systems.using(db):
        row = db.execute('SELECT value FROM settings WHERE key=?', (STATE_KEY,)).fetchone()
        state = json.loads(row['value']) if row else {}
        previous_day = state.get('day', '')
        if previous_day > day or (previous_day == day and state.get('complete')):
            return 0
        cursor = state.get('cursor', '') if previous_day == day else ''
        rows = db.execute("SELECT id,account_id FROM records WHERE kind='lead' AND id>? ORDER BY id LIMIT ?",
                          (cursor, limit + 1)).fetchall()
        changed = 0
        page = rows[:limit]
        for row in page:
            changed += _refresh_lead(service, db, row, at)
        progress = {'day': day, 'cursor': page[-1]['id'] if page else cursor,
                    'complete': len(rows) <= limit}
        db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (STATE_KEY, json.dumps(progress)))
        return changed
