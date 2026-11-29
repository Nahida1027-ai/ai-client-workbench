from pathlib import Path
root=Path(__file__).resolve().parent.parent
api=root/'docs/API_GUIDE.md';text=api.read_text(encoding='utf8').replace('版本0.4.0','版本0.5.0').replace('这48个路径','这51个路径')
old='普通业务列表兼容接口最多10000条，队列列表最多10000，导入批次列表最多1000；界面30条分页属于当前列表内分页。搜索和CSV导出也受列表上限影响。全量分页、十万条索引/聚合投影与流式导出尚未实现，不能把当前返回值理解为超出上限数据的全量结果。分析引擎单类记录扫描上限100万，仍需大容量性能验证。'
new='''新界面使用`GET /api/records-page/{kind}`，每页1至100条，默认30条；参数account_id、q、cursor。无关键词返回当前范围总数；搜索总数为null，不能用当前页条数充当总数。游标带签名，绑定成员、角色、当前账号权限及筛选，30分钟失效。按updated_at/id降序浏览，修改会导致记录移动，应刷新重新开始。普通记录、导入任务、发送任务均可继续翻页，不受旧列表窗口影响。

关键词经NFKC及大小写规范化，最多120字、8个词，全部词需符合。索引按账号域保存带密钥的BLAKE2检索标记，正文仍经Windows加密，采用无内容FTS5索引。原文核对避免片段组合导致假命中；高频词先检查最近记录，稀疏词使用索引缩小范围。每请求最多核对1000候选，剩余候选通过next_cursor继续。首次升级旧库在后台建索引，search_ready=false时应显示准备中。审计只读不能搜索正文。索引仍暴露重复频率和记录关联等元数据，不把它当作完全隐藏访问模式的方案。实现依据：[SQLite FTS5](https://www.sqlite.org/fts5.html)、[Python hashlib](https://docs.python.org/3.12/library/hashlib.html#blake2)。

`GET /api/record?id=...`读取单条详情并重新检查所属账号。客户选择器采用相同分页查询，可搜索和加载更多。`POST /api/export/stream`提交kind、password及可选account_id/q，按同一SQLite快照逐批输出全部匹配CSV，X-Export-Rows为实际匹配数；会话在批次和结束时复核。成功才发送HTTP正常结束块，客户端必须完整读取后确认成功。正文中的公式前缀转义，金额0保留。浏览器支持时直接写入用户选择的文件，其余浏览器下载时会缓存在浏览器内存中。导出期间修改的记录在下一次导出体现。

旧`records/{kind}`数组接口仍保留10000条窗口，导入任务旧接口1000批；响应标记窗口是否达到上限，供旧客户端识别。旧JSON导出不用于大容量场景，新界面已使用分批下载。分析报告单类记录扫描上限仍为100万。当前恢复入口备份最大512MB，大容量备份恢复和极长原文等负载仍需另行验收。十万条容量证据仅覆盖报告列明的基线，不证明全部后台任务繁忙时的表现。'''
assert old in text;text=text.replace(old,new);api.write_text(text,encoding='utf8')
guide=root/'docs/USER_GUIDE.md';text=guide.read_text(encoding='utf8').replace('0.4.0 使用说明','0.5.0 使用说明')
text=text.replace('普通列表和导出仍有10000条上限，十万条全量分页、流式导出和大容量验收仍待开发。','新界面已采用全量服务端分页与分批导出；旧客户端数组接口仍保留窗口上限。容量证据与限制见测试报告。')
if '# 0.5 使用补充' not in text:text+='\n'+(root/'docs/V05_NOTES.md').read_text(encoding='utf8')
guide.write_text(text,encoding='utf8')
readme=root/'README.md';text=readme.read_text(encoding='utf8').replace('当前版本 0.4.0 加入','当前版本 0.5.0 加入服务端全量分页、带密钥关键词索引、单快照分批CSV导出、可搜索客户选择器及十万条本机容量基线。0.4已加入');readme.write_text(text,encoding='utf8')
