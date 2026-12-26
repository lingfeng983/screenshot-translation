# 发布签名与自动更新校验链路

本文说明"安装包从构建到用户机器上被执行"这条链路上，现在有哪些校验、
分别拦住什么、以及启用代码签名需要做什么。

## 1. 现状：两层校验，签名层默认未启用

| 层 | 拦什么 | 现状 |
| --- | --- | --- |
| **sha256 摘要**（强制） | 下载到的文件不是 Release 附件那一个（传输损坏、CDN 缓存错版本） | 已启用，缺失或非 sha256 直接拒绝自动更新 |
| **Authenticode 签名 + 发布者指纹**（可选强制） | 附件与摘要同时被替换（仓库/发布凭证/CDN 任一环节失守） | 链路已实现；**未配置签名时只记警告** |

客户端实现在 `managers/update_installer.py`：

- `download()` → `_verify()` → `_verify_digest()`：强制 sha256
- `launch()` → `verify_publisher_signature()`：执行前再核一次签名
  （下载与启动之间安装包一直躺在临时目录，校验放在最后一步才不会被绕过）
- `expected_publisher_thumbprint()`：读取发布者指纹，优先级为
  环境变量 `ST_PUBLISHER_THUMBPRINT` > 随包资源 `publisher_thumbprint.txt`

## 2. 启用代码签名

发版脚本 `scripts/publish_release.py` 的 `step_sign()` 负责签名与指纹固化：

1. 配置环境变量 `ST_SIGNTOOL_COMMAND`（含 `$f` 占位符，指向待签名的 Setup.exe），例如：

   ```powershell
   $env:ST_SIGNTOOL_COMMAND = 'signtool sign /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 /n "Your Company" $f'
   ```

2. 跑发版脚本。脚本会：
   - 对 `release/ScreenshotTranslator-Setup.exe` 执行签名命令；
   - 用 `Get-AuthenticodeSignature` 验签，状态不是 `Valid` 或取不到 40 位指纹就**中止发版**；
   - 把指纹写进 `resources/publisher_thumbprint.txt`，随程序分发。
3. 客户端拿到指纹后，`verify_publisher_signature()` 从"警告"升级为"强制"：
   签名无效、签名者不匹配、或配了指纹却无法校验，都会拒绝自动更新。

> 指纹文件一旦随包发出，就等于给客户端下了"必须签名"的要求；之后发布的包
> 必须用同一张证书签名，否则老客户端会拒绝更新。换证书时要同时规划
> "新客户端认新指纹、老客户端拒新包"的过渡。

## 3. 本地自查

```powershell
# 看签名状态与指纹
Get-AuthenticodeSignature -LiteralPath .\release\ScreenshotTranslator-Setup.exe |
  Format-List Status, StatusMessage, SignerCertificate

# 只看指纹
(Get-AuthenticodeSignature .\release\ScreenshotTranslator-Setup.exe).SignerCertificate.Thumbprint
```

对照 `resources/publisher_thumbprint.txt` 里的值（40 位大写十六进制，无空格）。

## 4. 常见失败与处理

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `安装包未做 Authenticode 签名` | 发版时没配 `ST_SIGNTOOL_COMMAND` | 配好证书后重跑发版 |
| 状态 `NotSigned` / `UnknownError` | 签名命令没生效或证书链不可信 | 本地 `Get-AuthenticodeSignature` 复现，确认证书链与时间戳 |
| 状态 `HashMismatch` | 签名后文件被改动（重打包、压缩） | 签名必须是最后一步，之后不要再动安装包 |
| 客户端报"签名者不是受信任的发布者" | 指纹与随包资源不一致（换证书） | 同步更新 `publisher_thumbprint.txt` 并规划过渡 |
| 客户端报"无法验证安装包签名" | 运行环境取不到签名信息 | 配了指纹就必须能验；检查 PowerShell/系统组件可用性 |
| 时间戳缺失导致过期后失效 | 签名没带可信时间戳 | 签名命令加 `/tr` + `/td` |

## 5. 发版检查清单

- [ ] `pytest tests/ -q` 全绿
- [ ] `pytest tests/test_ui_visual_regression.py -q` 全绿
- [ ] 安装包能冷启动（托盘、快捷键、OCR、翻译四条主链路）
- [ ] `Get-AuthenticodeSignature` 状态为 `Valid`（启用签名时）
- [ ] `resources/publisher_thumbprint.txt` 与实际证书指纹一致
- [ ] CHANGELOG 写清本次发布内容
- [ ] Release 附件包含安装包与摘要（脚本会自动带上）
