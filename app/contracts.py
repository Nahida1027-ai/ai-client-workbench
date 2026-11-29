"""OpenAPI 3.1 contract for the local application's implemented HTTP surface."""
from copy import deepcopy
from . import VERSION
from .service import SCHEMAS,READONLY,ROLES

S={'type':'string'};I={'type':'integer'};B={'type':'boolean'};O={'type':'object','additionalProperties':True}
def obj(properties,required=()):return {'type':'object','properties':properties,'required':list(required),'additionalProperties':True}
def array(schema):return {'type':'array','items':schema}
def enum(*values):return {'type':'string','enum':list(values)}


def document(origin=None):
    record=obj({'id':S,'kind':S,'account_id':S,'version':I,'created_at':S,'updated_at':S},['id','kind'])
    error=obj({'error':S},['error']);csv=obj({'csv':S},['csv'])
    components={'Record':record,'Error':error,'CsvDownload':csv}
    for kind,details in SCHEMAS.items():
        if kind in READONLY:continue
        fields={};required=[]
        for key,(label,control,mandatory,*choices) in details['fields'].items():
            value={'type':'number','minimum':0,'maximum':1e12} if control=='number' else {'type':'string','maxLength':30000}
            value['description']=label
            if control=='select':value['enum']=choices[0]
            if mandatory:required.append(key)
            fields[key]=value
        components['Write_'+kind]=obj(fields,required)
    components['Write_customer']['properties']['contact_action']=enum('keep','set','clear')
    components['Write_customer']['properties']['contact_action']['description']='更新客户时默认keep，保留原始联系方式；set需完整contact及依据，clear显式清除。展示掩码不能覆盖原值。'
    components['ImportJob']=obj({k:(I if k in ('version','progress','total','valid','accepted','created','duplicates','errors_count') else S) for k in ('id','kind','account_id','status','version','progress','total','valid','accepted','created','duplicates','errors_count','reason','created_at','updated_at')},['id','kind','status','progress','total'])
    components['ImportJob']['properties'].update(errors=array(O),preview=array(O))
    paths={}
    def add(path,method,title,body=None,response=None,query=None,public=False,owner=False,description=''):
        operation={'summary':title,'operationId':method+'_'+path.strip('/').replace('/','_').replace('{','').replace('}',''),
          'description':description+(' 需要所有者权限。' if owner else ''),
          'security':[] if public else [{'sessionCookie':[],**({'csrfHeader':[]} if method=='post' else {})}],
          'responses':{'200':{'description':'操作成功。异步操作通过响应状态跟踪；不表示平台已发送或已送达。','content':{'application/json':{'schema':response or O}}},
             **{code:{'description':label,'content':{'application/json':{'schema':{'$ref':'#/components/schemas/Error'}}}} for code,label in [('400','输入无效、版本冲突或当前状态不允许'),('403','未登录、CSRF/Origin/Host不符或权限不足'),('404','入口不存在'),('500','内部错误，敏感细节不回传'),('503','恢复维护中或活动请求未排空')]}},
          'x-permission':'owner' if owner else ('public' if public else 'authenticated; account-scoped business data')}
        if method=='post':
            operation['requestBody']={'required':True,'content':{'application/json':{'schema':body or O}}}
            operation['parameters']=[{'name':'Origin','in':'header','required':True,'schema':S,'description':'必须等于当前本机服务源'}]
        if query:operation.setdefault('parameters',[]).extend({'name':key,'in':'query','required':required,'schema':schema} for key,schema,required in query)
        paths.setdefault(path,{})[method]=operation
        return operation
    def post(path,title,fields=None,required=(),**kw):return add('/api/'+path,'post',title,obj(fields or {},required),**kw)
    def get(path,title,**kw):return add('/api/'+path,'get',title,**kw)
    credentials=obj({'name':S,'password':S},['name','password'])
    for route,title in [('login','登录本机工作台'),('setup','首次初始化所有者')]:
        operation=add('/api/'+route,'post',title,credentials,obj({'user':O,'csrf':S,'phase':S},['user','csrf','phase']),public=True,
          description='仅验证密码并签发5分钟受限会话，必须完成验证器绑定或登录验证，才能访问业务API；不存在密码单因素放行。')
        if route=='setup':operation['parameters'].append({'name':'X-Launch-Key','in':'header','required':True,'schema':S,'description':'仅EXE生成的初始化入口持有；不得记录或分发'})
    get('status','读取初始化状态',response=obj({'initialized':B,'version':S,'maintenance':B},['initialized','version']),public=True,description='维护期间只返回已初始化、版本及maintenance，不读取业务数据。')
    get('me','当前成员、CSRF、表单定义与角色能力');post('logout','退出当前会话')
    get('mfa/status','当前验证阶段与剩余恢复码数量',description='允许受限成员会话，返回phase/csrf/user；仅codes_ack阶段回显本次待确认的恢复码，完成确认后不再回显。不得缓存。')
    post('mfa/enroll/start','本机生成验证器绑定二维码和手动密钥',description='仅首次绑定、已验证恢复码后的重绑或已验证旧因素的更换会话；密钥仅存在此受限会话，5分钟有效，未验证前不启用。')
    post('mfa/enroll/confirm','验证新因素并生成一次性恢复码',{'code':S},['code'],description='成功后轮换Cookie/CSRF，进入codes_ack，仍不能访问业务；旧因素、旧会话和旧恢复码失效。')
    post('mfa/verify','完成TOTP登录或消耗恢复码后重新绑定',{'code':S,'recovery_code':S},description='两者只能提交一个。验证码6位、30秒、最多前后一步，持久保存已接受步数防重放。恢复码一次性使用后仅进入recover_enroll，不授予业务权限；连续5次失败暂停5分钟，重启不重置。')
    post('mfa/ack','确认已安全保存恢复码并进入完整会话',{'saved':B},['saved'],description='saved必须为true，仅codes_ack可调用，轮换Cookie与CSRF。完整会话闲置30分钟、绝对8小时。')
    post('mfa/recovery-codes','密码及新TOTP验证后替换全部恢复码',{'reauth_password':S,'mfa_code':S},['reauth_password','mfa_code'],description='无论近期是否已验证，都必须验证新的TOTP；进入codes_ack，其他会话和旧恢复码失效。')
    post('mfa/replace','密码及旧因素验证后进入更换验证器',{'reauth_password':S,'mfa_code':S},['reauth_password','mfa_code'],description='新因素确认前旧因素继续有效，本会话仅可绑定/退出；新因素确认后其他会话失效。')
    post('mfa/member-reset','所有者核对后同时重置普通成员的密码与因素',{'id':S,'new_password':S,'reason':S,'reauth_password':S,'mfa_code':S},['id','new_password','reason','reauth_password','mfa_code'],owner=True,
      description='需所有者密码及新的TOTP；不能重置自己或所有者。成员旧密码、因素、恢复码和会话同时失效；新密码仅用于下次重新绑定。无所有者密码单因素重置后门。')
    from .system_tasks import TASKS
    get('system-tasks','读取指定账号后台任务权限',query=[('account_id',S,True)],response=array(O),owner=True)
    get('events','按当前账号范围分页查看内部事件',query=[('account_id',S,False),('status',enum('','PENDING','PROCESSING','DONE','FAILED','PAUSED','CANCELLED'),False),('cursor',S,False),('limit',{'type':'integer','minimum':1,'maximum':100},False)],
        description='默认FAILED；游标绑定当前成员、角色、账号域及筛选，30分钟失效；不返回事件payload、异常原文或业务正文。客服仅可查看客服事件。')
    get('events/history','查看内部事件处理和重试历史',query=[('id',S,True)],description='同账号域校验；最近100次处理与最近100次重试。审计成员只读，知识管理员与系统身份无权访问。')
    post('events/retry','密码及原记录复核后重新排队失败事件',{'id':S,'version':S,'password':S,'reason':{'type':'string','minLength':8,'maxLength':300}},['id','version','password','reason'],
        description='仅支持有执行凭据且原记录/客服模式未变的评分和客服事件；复核当前账号、角色及后台授权，一小时每事件最多10次。恢复取消的事件、旧无凭据事件、其他通知、发送记录及UNKNOWN均不能通过此入口重放。')
    post('system-tasks','再次验证后启停指定账号后台任务',{'account_id':S,'task':enum(*TASKS),'enabled':B,'version':S,'password':S},['account_id','task','enabled','version','password'],owner=True,
         description='系统身份不进入成员登录体系；按任务、账号、业务根记录绑定，撤权使已签发内存身份失效。启用恢复因该任务权限暂停的对应事件；不会重发未知发送结果，不会开放平台能力。导入仍需人工恢复已暂停批次。')
    post('sensitive/view','按用途再次验证后查看被隐藏联系字段',{'id':S,'password':S,'reason':{'type':'string','minLength':8,'maxLength':300}},['id','password','reason'],
      response=obj({'id':S,'fields':O,'display_seconds':I},['id','fields','display_seconds']),
      description='所有者，或拥有contact.view的运营/客服；再次复核当前账号范围、角色及授权，验证本人的密码并记录用途。响应只包含已隐藏的字段。展示60秒是客户端收起期限，不撤回已经合法获取的数据，也不授予平台联系许可。')
    get('record','按记录ID读取详情并复核当前账号权限',query=[('id',S,True)],response=record)
    components['RecordPage']=obj({'items':array(O),'total':{'type':['integer','null']},'has_more':B,'next_cursor':{'type':['string','null']},
      'search_ready':B,'index_pending':I,'scanned':I},['items','total','has_more','next_cursor','search_ready','index_pending'])
    operation=get('records-page/{kind}','全量范围的服务端游标分页',response={'$ref':'#/components/schemas/RecordPage'},
      query=[('account_id',S,False),('q',{'type':'string','maxLength':120},False),('cursor',S,False),('limit',{'type':'integer','minimum':1,'maximum':100,'default':30},False)],
      description='按updated_at/id降序，每页独立读取；数据被修改时刷新列表。游标绑定成员、角色、账号权限及筛选，30分钟失效。无关键词返回当前范围准确总数；关键词检索先经带密钥索引再核对原文，total为null。单次最多核对1000候选，仍有候选时返回has_more和next_cursor。旧库索引准备期间search_ready=false，不能解释为空结果。审计只读禁止正文关键词搜索。')
    operation['parameters'].append({'name':'kind','in':'path','required':True,'schema':enum(*SCHEMAS)})
    operation=post('export/stream','按账号和关键词导出全部匹配记录',{'kind':enum(*SCHEMAS),'account_id':S,'q':S,'password':S,'include_sensitive':B,'reason':S},['kind','password'],owner=True,
      description='单个SQLite快照内先确定全部字段，再逐批输出CSV；无10000条上限。Cookie会话在批次及结束时复核，失效则中断且不发送正常结束块。客户端必须完整接收分块响应后才确认文件成功，支持的浏览器可直接写入用户选择的文件。')
    operation['responses']['200']={'description':'完整CSV下载，保留数值0并转义公式；X-Export-Rows是快照内匹配行数。','headers':{'X-Export-Rows':{'schema':I}},'content':{'text/csv':{'schema':{'type':'string'}}}}
    get('stats','基础工作台统计');get('analytics','证据口径的数据分析',query=[('days',{'type':'integer','minimum':1,'maximum':365,'default':30},False),('account_id',S,False)])
    get('settings','读取设置，密钥只返回是否已配置');post('settings','保存设置与加密密钥',owner=True)
    policy_text={'type':'string','maxLength':60,'minLength':1}
    policy_fields={key:{'type':'array','items':policy_text,'maxItems':50} for key in ('keywords','exclude_words','need_terms','price_terms','booking_terms','context_terms','reject_terms','peer_terms','social_terms','support_terms')}
    policy_fields.update(name={'type':'string','minLength':1,'maxLength':80},service_area={'type':'string','maxLength':80},description={'type':'string','maxLength':2000})
    components['ScoringPolicy']={**obj(policy_fields,['name']),'additionalProperties':False}
    policy_ref={'$ref':'#/components/schemas/ScoringPolicy'}
    get('scoring-policy','读取获准账号的生效评分版本和草稿',query=[('account_id',S,True)],description='所有者或运营；没有已发布版本时使用原通用规则和业务配置快照。预置草案不会自动发布。')
    post('scoring-policy','保存评分规则草稿',{'account_id':S,'version':S,'config':policy_ref,'reauth_password':S},['account_id','version','config','reauth_password'],owner=True,description='校验当前版本；保存不改变当前生效规则。')
    reason={'type':'string','minLength':8,'maxLength':300}
    post('scoring-policy/publish','发布评分规则不可变版本',{'account_id':S,'version':S,'reason':reason,'reauth_password':S,'regrade_existing':B},['account_id','version','reason','reauth_password'],owner=True,description='发布已保存草稿。regrade_existing为true时排队重评账号内已有线索。联系许可和人工复核结果继续保留。')
    post('scoring-policy/regrade','启动或重试当前版本的批量重评',{'account_id':S,'version':S,'reauth_password':S},['account_id','version','reauth_password'],owner=True,description='绑定账号和当前规则版本，失败后从已提交的进度重试。返回含regrade的账号规则状态。')
    post('scoring-policy/restore','把历史评分版本复制成新草稿',{'account_id':S,'version':S,'revision':S,'reason':reason,'reauth_password':S},['account_id','version','revision','reason','reauth_password'],owner=True,description='恢复草稿后仍须发布才能生效；旧版本不被覆盖。')
    post('scoring-policy/preview','不保存的评分规则试算',{'account_id':S,'config':policy_ref,'source':obj({'content_text':{'type':'string','minLength':1,'maxLength':30000},'source_type':enum(*SCHEMAS['source']['fields']['source_type'][3]),'occurred_at':S},['content_text','source_type'])},['account_id','config','source'],description='所有者或运营；不调用模型，不创建客户、评分记录或许可。正文响应仍作联系信息脱敏。')
    page_query=[('before',{'type':'integer','minimum':0},False),('limit',{'type':'integer','minimum':1,'maximum':100},False)]
    get('scoring-policy/history','分页查看不可变评分规则版本',query=[('account_id',S,True)]+page_query,description='当前账号权限逐页复核，按版本号倒序，next_before为空表示没有下一页。')
    get('leads/score-history','分页查看线索的完整新增评分历史',query=[('lead_id',S,True)]+page_query,description='所有者或运营；当前账号权限逐页复核。保存规则快照、来源版本和摘要、分项、引用、模型名及当时人工标签。升级前缺失的历史不会伪造补齐。')
    post('action','执行业务状态操作',{'name':enum('analyze','analyze_ai','review','to_customer','publish','archive','takeover','release','draft','draft_ai','send','approve_draft','complete','toggle_rule','revoke','delete'),'id':S,'data':O},['name','id'],
         description='权限按具体动作复核。send仅创建幂等发送任务；未完成真实平台联调时阻断。review数据含status/reason；approve_draft含reason及可选text。')
    post('import','兼容的同步CSV导入',{'text':S,'account_id':S,'basis':S,'commit':B},['text','account_id','basis'],description='旧兼容入口，交互界面使用imports后台流程。')
    post('imports/columns','读取CSV列名与示例',{'text':S,'account_id':S},['text','account_id'])
    job={'$ref':'#/components/schemas/ImportJob'}
    post('imports/preview','校验列映射并创建加密暂存预览',{'text':S,'account_id':S,'basis':S,'mapping':{'type':'object','additionalProperties':S},'source_type':enum(*SCHEMAS['source']['fields']['source_type'][3])},['text','account_id','basis'],response=job)
    post('imports/commit','确认预览并排队导入',{'id':S,'version':I},['id','version'],response=job)
    post('imports/control','取消或以当前权限恢复导入',{'id':S,'action':enum('cancel','resume')},['id','action'],response=job)
    get('imports/job','读取单个导入任务',query=[('id',S,True),('preview',enum('1'),False)],response=job)
    get('imports/errors','导出所有错误行号，不包含完整原文',query=[('id',S,True)],response=csv)
    get('users','列出本机成员',owner=True,response=array(O))
    post('users','再次验证后新增非所有者成员',{'name':S,'password':S,'owner_password':S,'role':enum(*(r for r in ROLES if r!='所有者')),'accounts':array(S)},['name','password','owner_password','role'],owner=True)
    post('user-access','再次验证后调整角色、账号、停用及联系字段查看权限',{'id':S,'accounts':array(S),'active':B,'role':enum(*(r for r in ROLES if r!='所有者')),'contact_access':B,'password':S},['id','accounts','active','password'],owner=True,
         description='不能修改自己或其他所有者；支持重新启用已停用成员。contact_access仅可授予运营/客服。任何变更均使目标成员会话失效，要求重新登录。恢复备份保留当前授权，不复活旧权限。')
    post('password','变更本人密码并失效其他会话',{'old_password':S,'new_password':S},['old_password','new_password'])
    post('backup','创建本机加密备份',{'password':S},['password'],owner=True)
    get('backups','列出可恢复的本机备份',owner=True,response=array(O))
    get('backup-plan','读取每日备份计划、健康状态及最近20次执行',owner=True)
    post('backup-plan','保存每日备份计划并按明确选择注册或移除Windows任务',{'revision':S,'enabled':B,'mode':enum('runtime','windows'),'at':S,'retention_days':I,'password':S},['revision','enabled','mode','at','retention_days','password'],owner=True,description='Windows任务状态须读取响应plan.task_state/task_code，设置失败不会声称已安装。')
    post('backup-plan/check','核对当前Windows备份任务定义',{'password':S},['password'],owner=True)
    post('backups/restore','校验并恢复备份、删除重放、清除凭据和全部会话',{'name':S,'password':S},['name','password'],owner=True)
    operation=post('backups/restore-stream','验证后恢复本机备份并持续返回阶段进度',{'name':S,'password':S},['name','password'],owner=True,
      description='需完整MFA、本人密码及近期因素。成功受理后按NDJSON输出progress及最终result或error，HTTP200不表示恢复成功；客户端须完整接收结果和分块结束。关闭页面不撤销已开始的恢复；连接丢失时不自动重试。恢复期间其他业务503，status仍可读。最终替换采用SQLite事务式复制；当前权限/因素/预算/分派保留，删除重放，清除旧平台密钥和许可，成功后清除全部登录。磁盘预检替代固定512MB上限，不表示任意规模和机器均验收。')
    operation['responses']['200']={'description':'受理后的阶段流，每行是JSON；最终result才表示完成，error表示失败；无最终结果为未知。','content':{'application/x-ndjson':{'schema':S}}}
    post('retention','立即执行留存清理',owner=True)
    post('knowledge/preview','解析知识文件，不自动发布',{'filename':S,'base64':S,'account_id':S},['filename','base64','account_id'])
    get('knowledge/history','知识或事实历史版本',query=[('id',S,True)],response=array(O))
    post('knowledge/restore','历史内容恢复为新草稿',{'id':S,'version':I},['id','version'])
    post('knowledge/search','限定账号、业务线与有效期的混合检索',{'account_id':S,'question':S},['account_id','question'],response=array(O))
    post('knowledge/semantic-index','显式建立已发布知识的外部语义索引',{'account_id':S},['account_id'])
    get('autocare/status','自动客服配置及真实准入缺口',query=[('account_id',S,True)])
    post('autocare/mode','设置辅助、影子或已满足准入的自动模式',{'account_id':S,'mode':enum('辅助','影子','自动')},['account_id','mode'],owner=True)
    post('autocare/evaluate','评估低风险标准问答',{'conversation_id':S},['conversation_id'])
    post('autocare/review','人工复核影子结果',{'id':S,'verdict':enum('通过','不通过','严重问题'),'reason':S},['id','verdict','reason'])
    post('autocare/enable-conversation','为已核验官方会话启用自动准入',{'id':S},['id'])
    post('customers/link','双账号有权限且有证据的可撤销身份关联',{'left_id':S,'right_id':S,'evidence':S},['left_id','right_id','evidence'])
    post('customers/unlink','撤销身份关联',{'id':S,'reason':S},['id','reason'])
    get('customers/related','读取有权限的关联客户',query=[('id',S,True)],response=array(O))
    post('permissions','登记待核验联系证据，不授予真实许可',{'account_id':S,'identity':S,'purpose':enum('service_reply','opt_in_service'),'evidence':S,'expires_at':S},['account_id','identity','evidence','expires_at'])
    post('permissions/revoke','撤回许可并取消未调用任务',{'id':S,'reason':S},['id','reason'])
    post('delivery/check','检查草稿发送条件，不外发',{'draft_id':S},['draft_id'])
    post('delivery/reconcile','核实未知在途结果，不能核销调用中任务',{'id':S,'password':S,'outcome':enum('ACCEPTED','CONFIRMED_NOT_SENT'),'evidence':S},['id','password','outcome','evidence'],owner=True)
    get('audit','最近500条审计记录；所有者或审计只读',response=array(O))
    post('oauth/start','构造抖音官方授权入口，仍需获批应用',{'account_id':S,'client_key':S,'client_secret':S,'redirect_uri':S,'scope':S},['account_id','client_key','client_secret','redirect_uri','scope'],owner=True)
    post('oauth/finish','验证状态并交换正式HTTPS回调授权码',{'account_id':S,'callback_url':S},['account_id','callback_url'],owner=True)
    post('oauth/refresh','使用已绑定凭证刷新抖音账号授权',{'account_id':S,'reauth_password':S},['account_id','reauth_password'],owner=True,description='返回更新后的账号有效期和授权范围。刷新沿用当前账号及应用绑定。')
    get('oauth/webhook-config','查看抖音撤权回调配置及计数',query=[('application_id',S,True)],owner=True)
    post('oauth/webhook-config','设置或移除抖音撤权回调验签密钥',{'application_id':S,'action':S,'client_secret':S,'reauth_password':S},
         ['application_id','action','reauth_password'],owner=True,description='action为set或remove。set时需填写client_secret。回调监听与管理接口使用独立端口。')
    post('export','验证密码后安全导出CSV',{'kind':enum(*SCHEMAS),'password':S,'include_sensitive':B,'reason':S},['kind','password'],response=csv,owner=True,
         description='旧JSON兼容入口，新界面使用export/stream。此入口把完整结果放入内存，特殊队列仍受旧列表上限影响，请使用分批下载接口。')
    post('cleanup-account','断开后清理整个账号及依赖数据',{'id':S,'password':S},['id','password'],owner=True)
    post('conversations/activity','追加人工服务记录，答复时接管会话',{'conversation_id':S,'type':enum('入站咨询','人工服务答复','系统确认','解决情况评估'),'content':S,'occurred_at':S,'draft_id':S,'resolution':enum('已解决','未解决','未知')},['conversation_id','type','content','occurred_at'])
    get('conversations/assignees','列出当前账号可接收会话的成员',query=[('account_id',S,True)],description='仅所有者或运营；只返回启用且有此账号权限的所有者、运营和客服的ID、名称和角色。')
    get('conversations/assignment-history','查看会话最近100次分派变更',query=[('conversation_id',S,True)],description='仅当前会话范围内的所有者、运营或获派客服。理由中的已识别联系方式脱敏。')
    post('conversations/assign','分派、转派或退回待分派',{'conversation_id':S,'conversation_version':I,'assignment_version':S,'assignee_id':S,'reason':{'type':'string','minLength':8,'maxLength':300},'reauth_password':S,'mfa_code':S},
      ['conversation_id','conversation_version','assignment_version','assignee_id','reason','reauth_password'],description='仅所有者或运营；再次验证本人密码和近期MFA。assignee_id为空表示退回待分派；会话版本与分派版本均须匹配。真实变更递增控制版本、人工接管并取消此会话QUEUED/RESERVED任务，释放预留额度；CALLING/UNKNOWN保持原状，不能撤回已开始的调用。客服只能查看和处理当前分派给自己的会话及其草稿、活动、评测、发送队列和事件；账号级CRM与联系政策独立授权，关联客户不授予其他会话权限。')
    get('leads/assignees','列出有全部选中账号权限的线索处理成员',query=[('account_id',{'type':'array','minItems':1,'maxItems':100,'items':S},True)],response=array(obj({'id':S,'name':S,'role':S},['id','name','role'])),
      description='仅所有者或运营。account_id可重复传入；只返回启用且同时有全部账号权限的所有者、运营和客服。分配是内部职责，不授予客户联系许可、其他账号或会话权限。')
    post('leads/bulk','原子执行选中线索的分配、标签或复核',{
      'command_id':{'type':'string','format':'uuid'},'items':{'type':'array','minItems':1,'maxItems':100,'items':obj({'id':S,'version':{'type':'integer','minimum':1}},['id','version'])},
      'operation':enum('assign','tags','review'),'reason':{'type':'string','minLength':8,'maxLength':300},'owner_id':S,
      'tag_mode':enum('add','remove'),'tags':{'type':'array','minItems':1,'maxItems':20,'items':{'type':'string','minLength':1,'maxLength':24}},
      'status':enum('已确认','已排除','待复核'),'reauth_password':S,'mfa_code':S},
      ['command_id','items','operation','reason','reauth_password'],response=obj({'command_id':S,'operation':S,'count':I,'changed':I,'versions':{'type':'object','additionalProperties':I},'completed_at':S,'replayed':B}),
      description='仅所有者或运营，验证本人密码和近期MFA；逐条复核当前账号权限与版本，任一冲突整批回滚。assign的owner_id为空表示退回待分配；tags统一规范化，最终每条最多20个；review已确认可以执行已有内部跟进规则，与线索修改同事务。相同成员、编号和内容的重试返回原回执，恢复数据库后旧编号失效。既有CRM负责人不随此分配改变，也不创建联系许可、会话或外发任务。')
    for method in ('get','post'):
        operation=add('/api/records/{kind}',method,'读取业务列表' if method=='get' else '创建或版本校验后更新业务记录',
          body=obj({'record':{'anyOf':[{'$ref':'#/components/schemas/Write_'+k} for k in SCHEMAS if k not in READONLY]},'id':{'type':['string','null']},'version':{'type':['integer','null']}},['record']) if method=='post' else None,
          response=record if method=='post' else array(O),description='普通记录列表当前最多10000条，导入队列最多1000批，发送队列按其入口上限。审计只读会隐藏正文。派生数据不能直接写入。更新必须同时提交id与version。')
        operation.setdefault('parameters',[]).append({'name':'kind','in':'path','required':True,'schema':enum(*(k for k in SCHEMAS if method=='get' or k not in READONLY))})
        if method=='get':operation['parameters'].append({'name':'q','in':'query','required':False,'schema':S,'description':'在当前权限与列表上限内搜索；不是全量平台搜索'})
    get('openapi.json','当前本机应用接口契约')
    from .auth_gateway import PARTIAL_PATHS
    for path,methods in paths.items():
        for method,operation in methods.items():
            operation['x-auth-phase']='public' if path in ('/api/login','/api/setup','/api/status') else ('restricted or full' if path in PARTIAL_PATHS else 'full MFA session')
            if method=='post':operation['responses']['428']={'description':'需要再次验证；客户端收集所需字段后重新提交原操作，原请求没有执行业务变更。','content':{'application/json':{'schema':obj({'error':S,'code':enum('MFA_STEP_UP'),'need_password':B,'need_code':B},['error','code','need_password','need_code'])}}}
    return {'openapi':'3.1.0','info':{'title':'AI获客工作台本机HTTP接口','version':VERSION,
       'description':'仅限当前Windows本机127.0.0.1。密码通过仅签发5分钟受限会话，完成MFA才可访问业务；完整会话闲置30分钟、绝对8小时。写操作须Cookie、X-CSRF、精确Origin/Host。敏感操作需本人密码与5分钟内MFA证明，管理验证因素始终需要新TOTP；返回428时提供reauth_password或原操作的密码字段、mfa_code后重提。平台回调尚未实现。'},
       'servers':[{'url':origin}] if origin else [{'url':'http://127.0.0.1:{port}','variables':{'port':{'default':'8765','description':'每次EXE启动实际分配的本机端口，默认值只作文档示例'}}}],
       'paths':paths,'components':{'schemas':deepcopy(components),'securitySchemes':{
        'sessionCookie':{'type':'apiKey','in':'cookie','name':'ai_session'},'csrfHeader':{'type':'apiKey','in':'header','name':'X-CSRF'}}}}
