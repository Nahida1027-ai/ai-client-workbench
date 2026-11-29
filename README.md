# AI 获客工作台

B站与抖音多账号Windows本机工作台，供自有合法来源的线索分析、CRM跟进和客服辅助使用。

**当前主分支为0.18.0开发源码，最近已验收EXE为0.17.0。完整PRD仍在实现，真实平台搜索与消息收发尚未接通。** 2026年11月12日提出的虚拟键盘私信需求未实现。

- [下载最近已验收的Windows EXE](outputs/v0.17.0/AIClientWorkbench.exe)
- [查看当前进度和能力](docs/PROJECT_STATUS.md)
- [查看50轮对话更新记录](docs/CONVERSATION_UPDATES.md)
- [阅读完整PRD和技术架构](docs/PRD.md)
- [逐项实现状态和剩余工作](docs/IMPLEMENTATION_STATUS.md)
- [0.17.0使用说明与测试证据](outputs/v0.17.0/使用说明.md)
- [开源范围和文件校验清单](docs/PUBLICATION.md)

本仓库包含当前源码、测试、开发/验收脚本、报告及0.15/0.16/0.17独立交付目录。`outputs/`根目录旧文件保留作历史资料，优先使用`outputs/v0.17.0/`。0.18.0的回调和刷新进展详见[当前进度](docs/PROJECT_STATUS.md)及[回调部署说明](docs/DOUYIN_CALLBACK.md)。

项目原创源码采用MIT许可证。第三方组件沿用各自许可证，分发材料见[依赖许可说明](THIRD_PARTY_NOTICES.md)。


Windows 本机获客工作台，源码与产物位于本工作区。0.17.0 增加每日新鲜度重算和按账号批量重评。已通过273项自动测试、16组EXE界面流程及本机容量检查。交付目录为`outputs/v0.17.0/`。

工作区0.18.0源码已加入抖音授权续期，并通过模拟接口和本机权限测试。真实应用联调及新版EXE验收待完成。

已有多账号登记、成员与账号隔离、来源导入、规则及可配置AI评分、线索批量处理、CRM、知识审核与检索、客服草稿、会话分派、联系许可与发送队列、指标、审计、强制双重验证、删除重放和每日同机备份。平台真实搜索与消息尚未接入，发送仍受能力与许可闸门限制。完整目标和未完成项见`docs/IMPLEMENTATION_STATUS.md`；文件处理范围见`docs/FILE_PROCESSING.md`。

账号评分规则和历史说明见`docs/SCORING.md`。抖音超管身份及企业或个体工商户主体认证已完成，下一步的应用创建与能力申请清单见`docs/DOUYIN_APPLICATION.md`。

## 运行

双击 `outputs/v0.17.0/AIClientWorkbench.exe`。程序启动本机服务并在 Edge 或 Chrome 应用窗口中打开界面；无上述浏览器时使用默认浏览器。首次创建所有者账号并绑定验证器、保存恢复码；已有成员升级后首次登录也必须绑定。没有默认密码或演示客户。

默认数据位置：`%LOCALAPPDATA%/AIClientWorkbench`。业务记录和密钥使用 Windows DPAPI 绑定当前 Windows 用户加密；换电脑或用户不能直接解密备份。程序仅监听 `127.0.0.1` 随机端口，不应通过代理暴露公网。关闭管理页面不会终止服务，在控制窗口点击“停止服务并退出”。

## 从源码运行与构建

要求 Windows 10/11 x64、Python 3.12。完整构建运行 `./build.ps1`，先核对32个固定版本与wheel哈希的构建依赖，再执行测试，通过后在`work/candidate/AIClientWorkbench.exe`生成候选单文件EXE，并保存与测试、源码和构建输入绑定的清单。候选还需容量、界面和依赖核对，通过交付目录校验后才发布到独立版本目录。构建依赖只安装到工作区 `.venv`；准备好该环境后，用 `./.venv/Scripts/python.exe launcher.py` 运行源码。锁文件与核对范围见 `docs/DEPENDENCIES.md`。

测试：`./.venv/Scripts/python.exe -m unittest discover -s tests -v`。

开发隔离数据：`./.venv/Scripts/python.exe launcher.py --data-dir ./work/dev-data`。自动测试使用 `--headless --ready-file ./work/server-ready.json`，此文件含初始化密钥，只用于测试，不应公开或发布。

## 当前能力

账号登记、角色及账号范围、来源录入与CSV预览/导入、去重、后台规则评分、远程模型需求提取、原文证据校验、人工复核、CRM、任务、成交、知识与事实审核、客服检索与AI草稿、人工接管、禁止联系、内部自动规则、指标、审计、导出、备份及留存清理。

知识文件支持TXT/MD/DOCX/文字PDF，提取后预览保存为草稿；发布后使用分段及本地词项向量混合检索，保留历史并可回滚为新草稿。PDF不提供OCR。身份关联基于人工核实证据，可撤销，不会复制其他账号的联系许可。

抖音官方OAuth流程有实现，未获批应用与真实凭据时不能联调。B站OAuth、官方检索/评论/私信、外部Webhook未完成。标准问答可运行影子模式，自动模式须经过官方来源与质量门槛，并对每个真实会话明确允许；没有真实平台适配器，正式发送仍全部阻断。手动登记或审批证据不能直接放开发送。

本地规则明确标注，不能替代真实AI提取。远程AI支持配置完整HTTPS `chat/completions` 格式接口；没有内置密钥，网络调用需先配置供应商并确认其数据处理约定。

## 结构

`app/store.py` 加密持久化；`app/service.py` 业务及权限；`app/analysis.py` 规则与AI；`app/knowledge.py` 文件提取及分段检索；`app/customers.py` 身份关联；`app/delivery.py` 许可与持久发送引擎；`app/security.py` 加密及网络；`app/server.py` API和工作队列；`app/main.py` 控制窗口；`app/web/` 界面；`tests/` 业务与安全测试。

`app/system_tasks.py` 在服务内签发不可登录的后台身份，绑定任务/账号/根记录，不继承成员角色；导入逐行事务实时检查委托成员，恢复与撤权会使旧身份失效。`app/access.py` 管理成员联系字段授权及再次验证，`app/privacy.py` 生成默认脱敏投影。

## 数据与备份

备份在数据目录 `backups/`，保留期默认30天，可在每日备份计划中设置为7至365天；至少保留最新三份可用候选和最近已确认成功的备份，详见 `docs/AUTO_BACKUP.md`。设置中可恢复同机备份，恢复前验证密码并保存回滚备份；恢复会重放独立的 `privacy-ledger.jsonl` 加密删除日志，不恢复凭据、发送许可或自动客服模式，保留当前成员权限和已使用预算。不要手工替换数据库绕过恢复流程。跨机迁移、异地删除日志与完整隐私请求工作流仍在开发范围。

语义向量和重排使用独立HTTPS服务设置，默认关闭。建立语义索引会发送该账号已发布的知识片段，查询会发送咨询文本；没有内置服务密钥或模型。协议参照可配置的input/data.embedding及query/documents/results格式，需由供应商实际验证。

所有数据库文件仍需用Windows权限保护，DPAPI不防同一Windows用户下的恶意程序。备份保留期、确认机会与成交记录留存须由实际业务负责人核定。
