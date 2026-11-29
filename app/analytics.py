"""Evidence-aware funnel, response and cost reporting. Missing evidence remains unknown."""
from collections import Counter,defaultdict
import datetime as dt
import math
from .store import now
from .assignments import serialized,RELATED


def stamp(value):
    try:
        result=dt.datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return result.astimezone(dt.timezone.utc) if result.tzinfo else None
    except (ValueError,TypeError):return None


def percentile(values,fraction):
    if not values:return None
    values=sorted(values);index=(len(values)-1)*fraction;lower=math.floor(index);upper=math.ceil(index)
    return round(values[lower]+(values[upper]-values[lower])*(index-lower),1)


class Analytics:
    def __init__(self,core):self.core=core;self.store=core.store
    @serialized
    def add_activity(self,user,conversation_id,data):
        if not self.core.systems.is_actor(user):user=self.core.current_user(user['id'])
        self.core.writable(user,'conversation');conv=self.core.get(user,conversation_id)
        if conv['kind']!='conversation':raise ValueError('请选择客服会话')
        from .service import valid_time
        kind=data.get('type');content=str(data.get('content','')).strip()
        if kind not in ('入站咨询','人工服务答复','系统确认','解决情况评估') or not content or len(content)>10000:
            raise ValueError('请选择有效的记录类型并填写1至10000字内容')
        occurred=valid_time(data.get('occurred_at',''),'实际发生时间',True)
        if stamp(occurred)>dt.datetime.now(dt.timezone.utc)+dt.timedelta(minutes=5):raise ValueError('记录时间不能晚于当前时间5分钟以上')
        record={'name':conv['name'],'conversation_id':conv['id'],'type':kind,'content':content,'occurred_at':occurred,
                'origin':'人工记录','recorded_by':user['name'],'draft_id':'','direction':'inbound' if kind=='入站咨询' else 'outbound'}
        if kind=='人工服务答复' and data.get('draft_id'):
            draft=self.core.get(user,data['draft_id'])
            if draft['kind']!='draft' or draft['conversation_id']!=conv['id']:raise ValueError('所用草稿不属于此会话')
            record['draft_id']=draft['id'];record['ai_assisted']=draft.get('automatic') is True or draft.get('mode')=='远程AI'
        if kind=='解决情况评估':
            if data.get('resolution') not in ('已解决','未解决','未知'):raise ValueError('请选择解决情况')
            record.update(resolution=data['resolution'],direction='evaluation')
        if kind=='人工服务答复':self.core.action(user,'takeover',conv['id'])
        result=self.store.put('activity',record,conv['account_id']);self.store.log(user,'conversation.activity_recorded',result['id'],kind)
        return result

    def report(self,user,days=30,account_id=''):
        days=int(days)
        if not 1<=days<=365:raise ValueError('统计窗口需在1至365天之间')
        allowed=self.core.accounts(user)
        if account_id:self.core.check_account(user,account_id);allowed=[account_id]
        def all_rows(kind):
            rows=self.store.list(kind,allowed,limit=1000000)
            return [r for r in rows if self.core.assignments.can_read(user,r)] if kind in RELATED else rows
        current=dt.datetime.now(dt.timezone.utc);cutoff=current-dt.timedelta(days=days)
        def in_period(r,field='created_at'):
            time=stamp(r.get(field));return time is not None and cutoff<=time<=current
        leads=all_rows('lead');customers=all_rows('customer');deals=all_rows('deal');sources=all_rows('source')
        activities=all_rows('activity');convs=all_rows('conversation');costs=all_rows('cost');models=all_rows('model_run')
        customers_by_id={r['id']:r for r in customers};leads_by_id={r['id']:r for r in leads};sources_by_id={r['id']:r for r in sources}
        new_leads=[r for r in leads if in_period(r)];confirmed=[r for r in leads if r.get('status')=='已确认' and in_period(r,'confirmed_at')]
        missing_confirmation=sum(r.get('status')=='已确认' and not stamp(r.get('confirmed_at')) for r in leads)
        attributed=defaultdict(lambda:{'leads':0,'confirmed':0,'customers':set(),'revenue':defaultdict(float)})
        def source_name(lead):
            source=sources_by_id.get(lead.get('source_id'),{})
            return source.get('source_type') or '未关联来源'
        for lead in new_leads:attributed[source_name(lead)]['leads']+=1
        for lead in confirmed:attributed[source_name(lead)]['confirmed']+=1
        revenue=defaultdict(float)
        for deal in deals:
            if not in_period(deal,'occurred_at'):continue
            code=deal.get('currency','未知');amount=float(deal.get('amount',0));revenue[code]+=amount
            customer=customers_by_id.get(deal.get('customer_id'),{});lead=leads_by_id.get(customer.get('source_lead_id'),{})
            group=attributed[source_name(lead)];group['revenue'][code]+=amount
            if customer:group['customers'].add(customer['id'])
        cohort=[]
        for window in (7,30):
            end=current-dt.timedelta(days=window);start=end-dt.timedelta(days=days)
            mature=[r for r in leads if r.get('status')=='已确认' and stamp(r.get('confirmed_at')) and start<=stamp(r['confirmed_at'])<=end]
            mature_ids={r['id'] for r in mature}
            converted=set()
            for deal in deals:
                customer=customers_by_id.get(deal.get('customer_id'),{});lead=leads_by_id.get(customer.get('source_lead_id'),{})
                first=stamp(lead.get('confirmed_at'));sold=stamp(deal.get('occurred_at'))
                if first and sold and lead.get('id') in mature_ids and first<=sold<=first+dt.timedelta(days=window):converted.add(lead['id'])
            cohort.append({'window_days':window,'period_start':start.isoformat(),'period_end':end.isoformat(),
                           'mature':len(mature),'converted':len(converted),'observing':sum(stamp(r['confirmed_at'])>end for r in confirmed),
                           'rate':round(len(converted)/len(mature)*100,1) if mature else None})
        by_conv=defaultdict(list)
        for activity in activities:by_conv[activity['conversation_id']].append(activity)
        response={'manual':[],'official_accepted':[]};missing_response=0;unknown_time=0;ai_evaluated=0;ai_solved=0;ai_unknown=0
        for conv in convs:
            timeline=by_conv[conv['id']]
            inbound=sorted((r for r in timeline if r.get('type')=='入站咨询' and stamp(r.get('occurred_at'))),key=lambda r:stamp(r['occurred_at']))
            if not inbound:
                unknown_time+=1;continue
            first=inbound[0];start=stamp(first['occurred_at'])
            if not cutoff<=start<=current:continue
            replies=sorted((r for r in timeline if r.get('type') in ('人工服务答复','官方服务答复') and stamp(r.get('occurred_at')) and start<=stamp(r['occurred_at'])<=current),key=lambda r:stamp(r['occurred_at']))
            if not replies:missing_response+=1
            else:
                reply=replies[0];duration=(stamp(reply['occurred_at'])-start).total_seconds()
                label='official_accepted' if reply.get('origin')=='官方接口' and first.get('origin')=='官方接口' else 'manual'
                response[label].append(duration)
            used_ai=any(r.get('ai_assisted') for r in replies)
            if used_ai:
                evaluations=sorted((r for r in timeline if r.get('type')=='解决情况评估' and stamp(r.get('occurred_at')) and stamp(r['occurred_at'])<=current),key=lambda r:stamp(r['occurred_at']))
                state=evaluations[-1].get('resolution') if evaluations else '未知'
                if state=='未知':ai_unknown+=1
                else:ai_evaluated+=1;ai_solved+=state=='已解决'
        first_response={key:{'samples':len(values),'median_seconds':percentile(values,.5),'p95_seconds':percentile(values,.95)} for key,values in response.items()}
        cost_currency=defaultdict(float);categories=set()
        for cost in costs:
            if in_period(cost,'occurred_at'):
                cost_currency[cost['currency']]+=float(cost['amount']);categories.add(cost['category'])
        scope='';params=[cutoff.isoformat(),current.isoformat()]
        if allowed is not None:
            scope=' AND account_id IN ('+','.join('?' for _ in allowed)+')' if allowed else ' AND 0'
            params+=allowed
        with self.store.connect() as db:
            acl,acl_params=self.core.assignments.scope(user,'delivery','delivery_jobs')
            states=Counter({row['status']:row['n'] for row in db.execute('SELECT status,count(*) n FROM delivery_jobs WHERE created_at BETWEEN ? AND ?'+scope+acl+' GROUP BY status',params+acl_params)})
        called=sum(states[s] for s in ('ACCEPTED','REJECTED','UNKNOWN','CALLING','CONFIRMED_NOT_SENT'))
        day_counts=Counter((stamp(r['created_at'])+dt.timedelta(hours=8)).date().isoformat() for r in new_leads)
        return {'days':days,'timezone':'Asia/Shanghai','conversation_scope':'本人当前获派会话' if self.core.assignments.care(user) else '获准账号内的会话','source_coverage':'仅统计已合法接入或录入数据，不表示全平台覆盖',
          'new_leads':len(new_leads),'confirmed_in_period':len(confirmed),'missing_confirmation_time':missing_confirmation,
          'revenue_by_currency':{k:round(v,2) for k,v in revenue.items()},'revenue_basis':'人工成交记录，非官方交易核验',
          'cohorts':cohort,'attribution':[{'source':k,'leads':v['leads'],'confirmed':v['confirmed'],'customers_with_deals':len(v['customers']),
                    'revenue_by_currency':{c:round(a,2) for c,a in v['revenue'].items()}} for k,v in attributed.items()],
          'first_response':first_response,'missing_response':missing_response,'conversations_without_event_time':unknown_time,
          'response_basis':'基于首条有时间的咨询记录；历史无时间记录不推断。人工记录与官方接口接受回执分列；系统确认不算服务答复；均不等于客户已读',
          'ai_resolution':{'evaluated':ai_evaluated,'solved':ai_solved,'unknown':ai_unknown,'rate':round(ai_solved/ai_evaluated*100,1) if ai_evaluated else None,
                           'basis':'仅统计有AI答复使用记录且具备人工解决评估的会话，沉默不视为解决'},
          'costs_by_currency':{k:round(v,2) for k,v in cost_currency.items()},'includes_labor':'运营人工' in categories,
          'cost_per_confirmed':{k:round(v/len(confirmed),2) if confirmed else None for k,v in cost_currency.items()},
          'cost_basis':'手工登记的实际成本；未登记不等于零成本；币种不自动换算',
          'model_requests':len([r for r in models if in_period(r)]),'delivery_states':dict(states),
          'platform_acceptance_rate':round(states['ACCEPTED']/called*100,1) if called else None,'delivered':None,'read':None,
          'trend':[{'date':date,'leads':count} for date,count in sorted(day_counts.items())]}
