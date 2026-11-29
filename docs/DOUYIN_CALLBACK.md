# 抖音授权续期与撤权回调

本说明对应 0.18.0。平台真实联调需要获批的网站应用、经营账号授权和抖音控制台登记的 HTTPS 地址。

## 已授权账号续期

在「账号中心」打开已授权的抖音账号，点击「刷新抖音授权」，按提示验证所有者身份。程序使用已绑定应用和账号的续期凭证申请新的调用凭证。续期沿用原续期凭证的截止时间，凭证到期后需重新授权。返回范围缩减时，受旧授权约束的待发送任务会取消。[官方刷新凭证说明](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/account-permission/refresh-access-token)

## 配置撤权通知

1. 在已运行的工作台控制窗口停止服务。用以下命令重新启动，端口可替换成未占用的本机端口。

   ```powershell
   .\AIClientWorkbench.exe --douyin-webhook-port 12890
   ```

2. 在「账号中心」打开抖音账号，点击「抖音撤权回调」，填写网站应用的 Client Key、Client Secret 和当前所有者密码。
3. 在同机部署已登记域名的 HTTPS 入口。将公网 `POST /webhooks/douyin` 转发到 `http://127.0.0.1:12890/webhooks/douyin`，保留原始请求字节、`Content-Type`、`X-Douyin-Signature` 和 `Msg-Id`。管理界面使用另一端口，继续只供本机访问。
4. 在抖音开放平台的 Webhooks 设置中登记 HTTPS 地址，通过平台验证后订阅 `unauthorize`。可重新打开「抖音撤权回调」查看本机已撤权和未匹配条数。[官方 Webhooks 设置](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/webhooks/summarize) · [官方事件目录](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/webhooks/event-list)

回调监听随工作台运行。正式使用前，应在实际应用上核对验证应答、重试、消息编号和收到撤权后账号状态。消息送达、延迟和公网可用性由实际接入环境验证。

## 收到通知后

- 程序使用原始请求体核对签名，并按应用和经营账号匹配。匹配不到唯一账号的通知保存在隔离记录，所有者可查看数量并到官方后台核对。
- 对当前授权有影响的通知会清除本地凭证、更新授权版本、取消未调用平台的待发任务，并释放相应预留额度。这些变更与回执一起保存。正在调用和结果未知的任务仍需核对平台回执。
- 重复消息编号按应用去重。普通撤权通知的公开结构没有签名覆盖的事件时间。若首次收到一条延迟通知，程序按收到的撤权处理，经营账号可在官方后台核对后重新授权。
- 备份恢复清除授权凭证及验签密钥，保留当前回执以识别重复通知。恢复后需重新设置验签密钥并重新授权。

本入口处理普通 `unauthorize` 撤权通知。企业私信消息、经营关系事件、回调云端部署和实际获批能力仍须分别接入与验证。
