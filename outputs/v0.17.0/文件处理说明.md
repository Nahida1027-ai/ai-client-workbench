# 0.15.0 知识文件处理与限制

知识文件由独立的本机进程提取，预览后由有权限的成员保存为待审核知识。TXT、Markdown、DOCX和文字型PDF的处理流程相同。未审核的知识不会自动进入客服检索。

## 使用方式

在“知识库 → 导入知识文件”选择账号，填写标题、业务线、有效期和文件来源，选择文件后点击“提取并预览”。核对正文并修正后保存草稿。更换文件或修改表单会清除旧预览；处理期间修改内容，迟到的旧结果也不会覆盖新表单。

每个文件最大5MiB，PDF最多50页，提取正文最多60万字符；这是预览上限，单条知识正文仍最多3万字符，超过时须拆分或缩减后保存。每次最多等待30秒，同一程序同时处理两个文件；繁忙时会提示稍后重试。处理失败不会生成知识草稿，也不会回退到主程序直接解析。超限文件可先拆分或转换为纯文本；扫描PDF仍需先做OCR，本版尚未提供OCR。

程序不把上传文件作为公开附件保存；原文件内容通过本机管道传入解析进程，提取结果返回预览。成功预览记录账号范围、操作者和文件名；不把原文或异常堆栈写进预览审计。解析结束时再次核对当前成员角色、账号权限和登录会话，撤回权限后不返回正文。

## 已实现的资源控制

| 项目 | 控制 |
|---|---|
| 单次经过时间 | 30秒，包含进程启动和结果返回；超时结束该任务 |
| 单进程提交内存 | 256MiB |
| 同一解析任务总提交内存 | 384MiB |
| 单进程用户态CPU时间 | 配置为20秒；Windows周期检查，实际结束可能晚于阈值，另有30秒经过时间上限 |
| 单个任务进程数 | 最多2个，兼容Python启动器或单文件EXE的引导进程 |
| 返回消息 | 最多4MiB；还核对正文长度、文件名、摘要及字符数 |
| 并发解析 | 最多2个，超额请求明确拒绝 |
| 异常进程清理 | Windows Job Object关联实际工作进程，关闭任务句柄或宿主异常退出后结束所属进程 |

上述数值为Windows任务配置，不是整个桌面程序的内存上限；程序引导发生在文档传入前，完整峰值还需按实际场景测量。

文档字节只在确认实际工作进程身份、父子关系及任务关联之后发送。启动使用固定程序路径和参数，不通过命令行拼接执行文件名。子进程只继承必要的Windows环境变量，不转交模型密钥、代理凭据或Python加载配置。没有数据库、账号凭据、模型服务和Web服务初始化。

DOCX检查展开大小、正文大小和实体声明（包含UTF-16/32中的空字节表示）；不执行宏或下载外部链接。PDF检查页面数、内容流和字符数，空白页页码不计作有效正文。未知解析错误只返回固定提示。

## 验证范围及后续工作

已通过真实本机进程的内存、CPU、超时、输出上限、子进程数量、异常退出及父进程突然退出后清理测试；包含分段管道读写、大段中文与Emoji、畸形消息、两个并发请求、权限撤回和HTTP会话失效。打包后的实际程序已通过TXT、Markdown、DOCX、文字PDF、179999字符往返、空白PDF拒绝，以及错误后重试、表单改变后丢弃旧结果和保存草稿的界面流程。证据与最终EXE摘要绑定，详见交付测试报告。

这是进程与资源隔离。工作进程仍使用当前Windows用户身份；Job Object本身不阻止该用户权限范围内的文件或网络访问，不应把它当作完整操作系统沙箱。OCR、病毒扫描/隔离流程、文件与网络访问沙箱、完整原生组件和供应链审查仍在完整PRD范围内，尚未完成。

0.16.0的CPU限制用例读取Windows的实际限制配置和因超限而结束的进程数，同时测量用户态CPU时间。Windows定期核对已累计的CPU时间。程序还为单次提取设置30秒经过时间上限。[基础限制说明](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_limit_information) · [任务记账说明](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_accounting_information)

实现依据：[Windows Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)、[扩展资源限制](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information)、[进程关联与嵌套限制](https://learn.microsoft.com/en-us/windows/win32/api/jobapi2/nf-jobapi2-assignprocesstojobobject)、[进程快照与父进程标识](https://learn.microsoft.com/en-us/windows/win32/toolhelp/taking-a-snapshot-and-viewing-processes)、[PyInstaller无控制台标准流说明](https://pyinstaller.org/en/stable/common-issues-and-pitfalls.html#sys-stdin-sys-stdout-and-sys-stderr-in-noconsole-windowed-applications-windows-only)。
