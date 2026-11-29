from pathlib import Path
root=Path(__file__).resolve().parent.parent
changes={
'docs/IMPLEMENTATION_STATUS.md':'''\n## 0.12.0 搜索优化增量

已以覆盖索引执行逐条版本就绪检查，稀疏结果从FTS候选进入记录表再排序；修复NULL元数据不能正确回填的问题。保持当前账号/分派过滤、默认脱敏、片段原文核对和游标语义，并验证1000个假候选之后继续找到真实记录。新增五类典型搜索的十万条、十人并发HTTP实测与源码指纹绑定；最终数值及适用范围见本版测试报告和SEARCH_PERFORMANCE.md。规模化恢复、繁忙任务及真实业务评测仍待完成。
''',
'docs/USER_GUIDE.md':'''\n## 本机搜索优化与升级

0.12会为既有数据库建立元数据索引，首次启动可能需要等待。原有账号、双重验证、人工安排和数据保持现有规则；联系信息仍默认脱敏。索引缺失或过期时显示准备中，后台修复后才能搜索。更快的本机检索不提供平台搜索能力。性能及实测范围见“搜索性能说明.md”。
''',
'docs/API_GUIDE.md':'''\n## 搜索执行计划（schema v11）

新增ix_records_readiness与ix_index_readiness覆盖索引；就绪检查采用当前版本的正向存在判断，缺失、过期及NULL均拒绝搜索，后台回填修复。稀疏查询由FTS候选驱动记录读取，全部账号、身份关联和分派过滤仍在分页前执行；解密后核对可见文本，最多1000候选并可继续翻页。接口和游标格式不变，参见SEARCH_PERFORMANCE.md及本版实测报告。
'''}
for relative,addition in changes.items():
    path=root/relative;path.write_text(path.read_text(encoding='utf8')+addition,encoding='utf8')
path=root/'README.md';text=path.read_text(encoding='utf8').replace('当前版本 0.12.0 加入线索','当前版本 0.12.0 优化十万条数据下的高频、罕见词及无结果检索，保留逐条索引完整性和脱敏核对；已有线索')
path.write_text(text,encoding='utf8')
