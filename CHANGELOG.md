# 更新日志 (CHANGELOG)

所有显著改动记录于此。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。

## [v1.17.0] — 2026-12-30

### 修复
- **设置页「测试翻译」隔离**：改用独立内存配置快照 + 独占短生命周期 `requests.Session`
  （用完即关），不再把未保存的表单密钥写进实时 `ConfigManager` 内存，避免随后任意一次
  setter 落盘把测试密钥泄进 `config.ini`（`main.py`）
- **逐块翻译并发与连接生命周期**：逐块翻译改用 `TranslationManager` 常驻 4 线程池
  并复用 thread-local Session；`reload_config` 关闭旧 Session 并通过代际标记让其它线程
  自动换新 Session；OCR 不再向共享 provider 实例并发写 `deadline`（`managers/translation.py`、
  `managers/ocr.py`、`managers/screenshot.py`）
- **全局热键与托盘**：键盘钩子回退开启 `suppress=True`（避免热键透传给占用方重复触发）；
  监听器重建迁移全部热键容器引用，不再只恢复单条热键；双后端注册均失败时看门狗可在主线程
  自动重试自愈；托盘通知加序号定时器，旧定时器不会提前撤掉新通知（`managers/hotkey.py`、
  `managers/tray.py`）
- **遮罩交互与失败态**：失败卡片自动避让工具条；翻译模式开放悬停/单击选窗；结果态支持滚轮
  三态切换与右键上下文菜单；初始 0.35s 微选区防误关；浮层按所在显示器局部区域夹取；复制失败
  给出 toast 提示；翻译态保存统一走 `[Capture]` 配置；吸管取色同步工具条色盘并联动放大镜；
  放大镜按物理像素整数倍放大与物理屏幕坐标显示；混合 DPI 多屏真正支持覆盖全部显示器
  （按物理像素虚拟桌面 `SetWindowPos` 对齐并实测 `ClientToScreen`/`GetClientRect` 局部线性映射），
  同时 `_run_screenshot` toggle 取消分支忽略遮罩刚弹出 0.35s 内的重复触发，真正堵住托盘双击
  秒开秒关（Esc/关闭按钮直连取消路径不受影响）（`managers/screenshot.py`、
  `managers/capture_session.py`、`managers/capture_editor.py`、`managers/capture_magnifier.py`）
- **遮罩绘制开销与复杂背景覆盖**：有选区/结果矩形时外部暗化只画选区外 4 块互补矩形，选区底图
  按源图像 `sourceRect` 局部贴图（不再整屏铺亮图+整屏暗角+重画选区三次全屏级绘制）；复杂花纹/立绘
  背景块改用局部高斯模糊原图底 + 背景色半透明薄雾融合覆盖，纯色 UI 背景仍走单矩形快速路径；
  QSpinBox 增加键盘 `↑/↓` 输入提示与悬停/聚焦边框高亮（`managers/screenshot.py`、
  `managers/result_render.py`、`managers/styles.py`、`main.py`）
- **工具条与长截图**：工具条超宽支持 `»` 溢出菜单收纳，不再直接砍掉语言下拉或字号色盘；
  长截图改走独立 daemon 抓帧线程（不占业务 4 线程池），达到高度/段数/时长上限或抓帧中断提前
  收尾时在结果窗顶部明确提示「长图未完整」，并减少拼接时的整段位图拷贝
- **窗口枚举与钉住窗**：磁吸与活动窗口截图统一优先取 DWM 可见边框（检查 HRESULT 防全零覆盖），
  全屏宿主过滤改用虚拟桌面总面积避免误滤副屏最大化窗口；钉住窗支持四边/四角拖拽缩放、光标方向
  反馈、右上角悬浮关闭按钮与 `quick_save` 配置（`managers/window_enum.py`、
  `managers/pin_window.py`）
- **设置页与打包**：QSpinBox 滚轮不再误改数值（与 QComboBox 一样转发给页面滚动区）；快捷键
  汇总区分「被其它程序占用」与「注册服务不可用」；新手引导补齐中文字体与蓝色主按钮样式；
  背景取色环带众数占比低时回退颜色中位数；打包配置恢复 WebP 编码插件（`qwebp.dll`、
  Pillow `_webp`），WebP 保存格式在打包版真正可用，缺失编码器时仍自动回退 PNG（`main.py`、
  `managers/onboarding.py`、`managers/result_render.py`、`screenshot-translator.spec`）

## [v1.16.1] — 2026-12-27

### 变更
- **撤销 / 重做图标**：重画为方向相反的回弯箭头（箭尖朝左 / 朝右），比原来的
  弧线 + 折线更易区分（`managers/vector_icons.py`）
- **复选框选中态**：由纯色蓝方块改为蓝底白色对勾（随包资源
  `resources/checkbox_check.svg`），悬停选中态同步提亮
  （`managers/styles.py`、`screenshot-translator.spec`）
- **数值框去掉上下箭头**：`QSpinBox` / `QDoubleSpinBox` 的增减按钮与箭头收成
  0 尺寸，文本区占满整行（`managers/styles.py`）

### 修复
- **CI 在 `QApplication` 构造处访问冲突崩溃**：无约束安装解析到上游新发布的
  `PyQt5 5.15.12`（cp310-abi3 轮子 + `PyQt5-sip 12.20.2`），在 Python 3.12 / 3.14
  上 `QApplication([])` 直接 access violation 退出（5.15.10 / 5.15.11 正常）。
  CI 安装改用 `-c constraints.txt` 与发版验证过的版本保持完全一致，
  `requirements.txt` 同步排除 `PyQt5 5.15.12`
  （`.github/workflows/ci.yml`、`requirements.txt`）
- **长截图上下反复滚动拼出重复内容**：只靠底部条带单向匹配时，向上滚动的帧在
  重复排版/白底稀疏页面上也会凑出低分假匹配，被当成向下滚动又接一段，同一屏内容
  因此在长图里重复出现。`find_overlap` 现在增加两层校验——整段重叠区的边缘结构
  覆盖率（允许 ±1px 亚像素抖动，真滚动接近 1、错配明显偏低）与反向匹配分数
  （当前帧底部在上一帧里能匹配得更好说明在往上滚），任一不过即视为没匹配上；
  底部条带全为纯色时也不再随手取位置，而是逐段向上扩到有内容为止。
  新增三例回归测试：向上帧不再被当成重叠、多次上下滑动长图只向下增长、
  滚回多屏后再滚下来仍能继续接上（`managers/capture_scroll.py`、
  `tests/test_capture_features.py`）

## [v1.16.0] — 2026-12-26

### 新增
- **本地会话埋点**：一次「截图翻译 / 仅截图 / 文本翻译」记成一条结构化 JSONL 事件
  （阶段耗时、动作计数、结果分类、结束原因），只记标量，**不含任何文本内容**，
  只写本机文件、不联网，可在设置页关闭；事件文件不入版本库
  （`managers/telemetry.py`、`tests/test_telemetry.py`）
- **首次运行三步引导**：新装后先讲清「怎么用 / 翻译接口要不要配 / 哪些会联网」，
  看完或点跳过都幂等写 `onboarding_done`，托盘菜单可重看；引导里按当前配置展示
  快捷键，不再写死旧默认值（`managers/onboarding.py`）
- **脱敏问题反馈包**：托盘「问题反馈」把 README、环境信息、脱敏后的配置、日志尾部
  与埋点摘要打成 zip，密钥 / token / 邮箱 / 用户名路径一律替换成 `***`；
  不联网、不自动上传、不含识别与翻译出的文字，由用户自行决定是否发送
  （`managers/feedback.py`）
- **失败态操作条**：识别或翻译失败时不再只剩键盘动作，给出可点击的「重试」以及
  仍然可用的兜底动作（复制原文 / 复制原图 / 保存原图）与一行诊断说明，按钮一律用
  文字而非图标（`managers/failure_toolbar.py`）
- **OCR 启动预热**：模型加载提前在启动阶段付掉，第一次截图不再卡这一下；空结果
  自动 2x 放大重试一次，进度文案改为两阶段（`main.py`、`managers/ocr.py`）
- **快捷键冲突强干预**：设置页给出冲突结论摘要 + 「一键换成可用组合」（程序探测
  候选里第一个未被占用的组合填入输入框，保存后恢复原生注册）；有冲突时打开设置
  直接落在「快捷键」页，托盘合并为一条通知（`main.py`、`managers/hotkey.py`）
- **本地使用统计面板**：隐私页新增开关、摘要与「清空」，把埋点这件事摆在明面上
  （`main.py`）
- **UI 视觉回归**：`scratch/visual_check.py` 升级为 CI 可跑的
  `tests/test_ui_visual_regression.py`（11 例：各状态离屏渲染 + 结构断言，
  `ST_VISUAL_SHOTS=1` 才写 PNG），README 补上界面预览截图
- **文档**：新增 `docs/dependency-upgrade-policy.md`（分层 / 流程 / 回滚 / 坑位）与
  `docs/release-signing.md`（发布签名链路）

### 变更
- **快捷键默认值**：截图翻译 `alt+z` → `ctrl+alt+z`，仅截图 `ctrl+alt+z` →
  `ctrl+alt+x`——`alt+z` 常被其它截图 / 剪贴板工具占用（`config.example.ini`）
- **托盘交互**：左键单击 / 双击由「打开文本翻译页」改为直接开始截图翻译（主用途
  一次点击直达），右键菜单按使用频率重排并加入「新手引导」「问题反馈」
  （`managers/tray.py`）
- **设置页分页**：原来六个分组堆在一张长表单里，现在拆成 常用 / 截图 / 快捷键 /
  隐私 四页，每页自带滚动区，滚轮事件转交给所在页；操作行固定在标签页下方
  （`main.py`）
- **术语统一**：「纯截图」统一为「仅截图」；长截图在工具条与横幅上标注为
  **实验特性**，README 补充已知局限（视频 / 动画、吸顶导航、懒加载占位会导致拼接
  错位）（`managers/scroll_banner.py`、`README.md`）
- **结果工具条**：文本 / 图片动作加分组小标题，底部脚注不再被截断
  （`managers/overlay_toolbar.py`、`managers/result_render.py`）

### 重构
- **`managers/screenshot.py` 拆分**：长截图控制横幅 → `managers/scroll_banner.py`；
  仅截图编辑态编排 → `managers/capture_session.py`（`CaptureSessionMixin`，
  行为不变，方法仍挂在 `ScreenshotWidget` 上）；打包配置补齐新模块 hiddenimports
- **依赖策略**：`constraints.txt` 与 `requirements.txt` 分层职责在文档中固化

### 修复
- 埋点区分「选区阶段取消」与「看完结果关闭」，修正仅截图路径被误记为
  `translated` 模式；翻译链路支持 `cache_hit` / `served_by` / `used_fallback` /
  `failed` 回填
- 原生快捷键后端的重复占用告警降为 debug，埋点按「动作 + 组合键」去重上报
- 引导与视觉回归用例覆盖 `_frozen_pixmap`，避免离屏渲染抓进真实桌面

## [v1.15.0] — 2026-12-25

### 新增
- **选区边线悬浮反馈**：截图完成后鼠标移到选区边线上时，命中的那几条边加粗并
  提亮（外圈发光 + 亮色实线），八向手柄同步放大；拖动缩放过程中高亮锁在被抓的
  边上，不再跟着光标一闪一闪；鼠标移出遮罩时高亮立即收掉
  （`managers/screenshot.py`）
- **钉住窗口边线提示**：鼠标贴到钉屏窗口边缘 6px 内时描边加粗提亮，滚轮缩放后
  按当前光标重新判定（`managers/pin_window.py`）
- **长截图预览描边**：结果窗预览图常态 1px 灰描边，鼠标移上转为蓝色加粗
  （`managers/scroll_result.py`）

### 修复
- **在图里操作时悬浮边线没有缩放光标**：刚画完一笔标注后图元处于选中态、工具非
  select，移动事件必然被标注控制器接管，宿主的光标反馈永远不会执行——而按下时
  边框确实优先被抓，等于「能拖但看不出能拖」。现在编辑控制器只是悬停（未在拖动
  图元/落笔/擦除）时补一次只针对边角的缩放光标，画笔与取色器自己的光标不受影响
  （`managers/screenshot.py`、`managers/capture_editor.py`）

## [v1.14.0] — 2026-11-15

### 新增
- **文本翻译自动识别**：目标语言默认「自动识别」，按原文字符占比判定中文→英文 /
  英文→中文，纯数字与符号回落到全局目标语言，日文假名与韩文谚文不误判；
  操作行实时显示识别出的方向，也可在右上角手动指定目标语言
  （`managers/translate_window.py`）
- **下拉箭头与快捷键直接录入**：新增 `ChevronComboBox`（QPainter 画细 V 形箭头，
  修复旧 QSS 把 down-arrow 渲染成方块的问题），设置页与文本翻译页的下拉全部替换；
  快捷键改为点输入框后直接按组合键录入，Esc 取消、Delete 清空、只按修饰键继续等
  （`managers/toolbar_combo.py`、`managers/styles.py`、`main.py`）
- **长截图结果预览窗**：拼接完成后打开可滚动 / 等比缩放的非模态结果窗，复制与保存
  都使用未缩放原图；快速保存直接写盘，避开已销毁遮罩的关闭回调
  （`managers/scroll_result.py`、`managers/screenshot.py`）
- **仅截图工具条排序**：输出组统一为 保存→钉住→取消→复制，纯截图分支的复制按钮
  移到公共尾部之后且不再可折叠
  （`managers/capture_toolbar.py`、`managers/overlay_toolbar.py`）

### 安全
- **自动更新链**：远端 `tag_name` 整串严格校验（`v?x.y.z` + 可选短后缀），下载目录
  再做白名单与 `commonpath` 越界检查；附件名与直链协议/域名同样校验
  （`managers/update_checker.py`、`managers/update_installer.py`）
- **强制 sha256 摘要**：附件缺 digest、算法不是 sha256 或格式不对时不再静默跳过，
  下载前就拒绝；新增可选的 Authenticode 发布者签名校验，发版签名成功后把证书
  指纹写入随包分发的 `publisher_thumbprint.txt`，客户端据此强制核对签名者
  （`managers/update_installer.py`、`scripts/publish_release.py`、
  `scripts/setup.iss`、`screenshot-translator.spec`）
- **快捷键必须带修饰键**：录入框、保存校验与键盘钩子后端三处都拒绝裸键，避免
  全局劫持普通按键；具名键校验不再无脑去掉空格（`main.py`、`managers/hotkey.py`）
- **发版预检前置**：干净工作树、CHANGELOG、tag/HEAD 一致性、版本号可写等只读检查
  全部排在所有写操作之前；git 提交改为显式文件清单，附件改为流式上传
  （`scripts/publish_release.py`）

### 修复
- 迟到的长截图结果不再清掉新一轮的完成/取消令牌；翻译页「清空」会作废在飞请求
  并结束忙碌态；长截图 BitBlt/GetDIBits 失败路径恢复旧 GDI 对象
  （`managers/screenshot.py`、`managers/translate_window.py`、
  `managers/capture_scroll.py`）
- 配置损坏时的备份改为带时间戳、不覆盖历史备份；旧版配置与缓存迁移成功后清理
  程序目录里的明文副本，删不掉时给出明确告警（`config.py`、`managers/app_paths.py`）
- 证书回退下载不再把 5 秒连接超时当成每次 socket 读的限时
  （`managers/update_installer.py`）

### 隐私与工程
- 设置页新增「隐私」分组：翻译缓存开关、退出时清空、立即清空、免费第三方兜底
  与启动预热开关；未显式开启时主接口失败不再自动把原文发给第三方
  （`main.py`、`config.py`、`managers/translation.py`、`managers/cache_manager.py`）
- 依赖增加可复现的 `constraints.txt` 与 `pytest.ini`，补 CI 工作流
  （语法检查 + ruff + mypy + 全量测试）；修正 README 与实现漂移，文本翻译页的
  语种识别支持中文夹英文/日文/韩文/纯符号
  （`requirements*.txt`、`.github/workflows/ci.yml`、`pyproject.toml`、
  `README.md`、`managers/translate_window.py`）
- 明文翻译缓存落盘前收紧文件权限（POSIX 下 `0o600`），与 `config.ini` 一致
  （`managers/cache_manager.py`）

## [v1.13.0] — 2026-11-12

### 变更
- **长截图改为用户自己滚动**：不再注入任何滚轮消息、也不再搬动光标。点工具条
  「长截图」后遮罩让开，你自己滚页面，后台按固定间隔（默认 120ms）只抓选区那一
  小块（BitBlt，实测约 7ms/帧，整屏 ImageGrab 要 50ms，撑不住持续轮询；失败自动
  退回整屏抓拍），用条带模板匹配把新增内容接上。选区外的横幅实时显示已拼接高度
  与段数，并区分「等你滚动」「继续滚动」「正在往上滚」「滚太快出现断层」几种状态；
  点「完成」或再按一次截图快捷键结束并复制长图，点「取消」丢弃。原来的 15 秒总
  时限改为 10 分钟兜底，忙碌态 watchdog 同步放宽
  （`managers/capture_scroll.py`、`managers/screenshot.py`）
- **选区移动/缩放后重新取景**：编辑态原先禁止缩放、平移时把旧像素与标注一起搬走，
  现在四边四角都能拖拽缩放，平移与缩放松手都按新范围从冻结的整屏图重裁；旧标注
  属于旧画面，一并清空并给出提示。抓边框优先于标注工具，任何工具下都能缩放选区
  （`managers/screenshot.py`、`managers/capture_editor.py`）
- **线宽/字号档位加密**：线宽 2~8 px 逐像素一档（原 2/4/7），字号 8~32 px
  每 2 px 一档（原 14/18/24/32），默认仍是 4 px / 18 px
  （`managers/capture_annotation.py`、`managers/capture_toolbar.py`）
- **「清空标注」与「取消」图标分开**：清空改成垃圾桶，取消保留红色叉号
  （`managers/vector_icons.py`、`managers/capture_toolbar.py`）
- **配置项调整**：`[Capture]` 去掉 `scroll_step`，`scroll_delay_ms` 改为
  `scroll_poll_ms`（抓帧间隔，默认 120），新增 `scroll_max_height`（长图高度上限，
  默认 12000）；老配置里的这两个死键启动时自动清掉，设置页对应项同步改为
  「长截图抓帧间隔」「长图最大高度」
  （`config.py`、`config.example.ini`、`main.py`）

### 修复
- **老配置缺段时值迁移被跳过**：加载时写的是 `_migrate_sections() or
  _migrate_values()`，缺段的文件补完段就短路落盘，非法目标语言与已废弃的
  OCR/LLM 键要等到下次启动才清掉。两步改为都执行
  （`config.py`）
- **字号下拉弹出列表露出浅色底**：全局浅色样式给 `QComboBox QAbstractItemView`
  留了 4px 内边距，滚动条的 margin 又不被 QSS 背景覆盖，13 档字号滚起来时右侧会
  露一条亮边。工具条自己声明内边距并把滚动条 margin 归零，整条弹出列表统一深色
  （`managers/capture_toolbar.py`）

## [v1.12.0] — 2026-11-11

### 变更
- **更新改成一键完成**：检查到新版本后确认「立即更新」，程序自己下载安装包（进度框
  显示已下载/总大小，可取消）→ 校验大小、MZ 头与 GitHub 附件的 sha256 摘要 →
  静默启动安装程序并退出本体 → Setup 装完自动把程序重新打开。不再给发布页地址让
  用户手动下载；发行版没挂安装包时直接提示"暂无可下载的安装包"
  （`managers/update_installer.py`、`managers/update_checker.py`、`main.py`、
  `scripts/setup.iss`）

### 修复
- **证书链差异下自动更新必然失败**：requests 自带 certifi 证书库，企业代理或系统
  根证书不同时报 `CERTIFICATE_VERIFY_FAILED`（本机实测 github.com 下载直链就走不通，
  而 api.github.com 正常）。下载改为失败后改用 urllib 走 Windows 系统信任库重试，
  两条路都失败才报错，不做 `verify=False` 这种跳过校验的兜底
  （`managers/update_installer.py`）

## [v1.11.1] — 2026-11-11

### 修复
- **工具条下拉被全局样式撑宽**：全局浅色样式给 `QComboBox` 留了 `min-width: 120px`
  和 22px 的箭头区，浮层工具条里的目标语言/线宽/字号/颜色下拉跟着变成 130px 上下，
  比文字宽出一大截。现在工具条自己声明 `min-width: 0px` 并把箭头区收到 12px，宽度
  按字体度量实测（内容宽度 + 边框/内边距/箭头的实测占位）刚好放得下「中文」「4 px」
  与色块；箭头改为自绘细 V 形（QSS 用 border 拼三角在 Qt 里只会画成小方块）。颜色
  下拉按色块定宽，弹出列表单独放宽到放得下「自定义…」
  （`managers/toolbar_combo.py`、`managers/capture_toolbar.py`、
  `managers/overlay_toolbar.py`）

## [v1.11.0] — 2026-11-10

### 新增
- **标注可回头再调**：最近一次落笔的图元保持可选中——拖着移动、拖八向手柄缩放、
  滚轮在预设档位里调线宽（文字调字号、序号调倍率）；左键点别处取消选中，再点
  一下标注可重新选中并接着拖；单击不拖不留空撤销
  （`managers/capture_editor.py`、`managers/capture_annotation.py`）
- **橡皮擦工具**：标注工具增至十种，擦头随线宽加大，只擦命中笔画/边框/填充的
  图元，一次按下到松开只算一步撤销（`managers/capture_annotation.py`、
  `capture_editor.py`、`capture_toolbar.py`、`managers/vector_icons.py`）
- **角标与手柄的悬停动画**：选区四角标记、结果态八向手柄、编辑态选中框手柄在
  鼠标靠近时放大发亮（白→蓝），移出后回落；动画由 16ms 定时器推进，到位即停表，
  静止时零开销（`managers/screenshot.py`、`managers/capture_editor.py`）
- **工具条下拉定宽、颜色改下拉**：线宽/字号/目标语言三个下拉固定成约 2 个汉字的
  宽度（按字体度量算，条目更宽时不裁字），语言完整名放进弹出列表并补 tooltip；
  8 个色块改成带色块图标的下拉，末尾「自定义…」走取色对话框，取消则退回原色
  （`managers/capture_toolbar.py`、`managers/overlay_toolbar.py`）

### 变更
- **烧录语义的边界**：标注仍是最新一笔可直接编辑、更早的仍只受整步撤销影响；
  `Shape.transformed()` 始终产出新对象，撤销快照不会被就地改写
  （`managers/capture_annotation.py`、`managers/capture_editor.py`）

### 修复
- **`select` 工具下选区整体平移卡死**：残留选中的图元会把鼠标移动事件吞掉，
  改为只在非 `select` 工具时消费（`managers/capture_editor.py`）
- **在标注上单击一下会多出一步空撤销**：撤销快照延迟到图元真正被改动时才拍
  （`managers/capture_editor.py`）
- **取消选中后无法再点回已有标注**：按下时先做图元命中测试，命中即选中并可拖走
  （`managers/capture_editor.py`）

### 测试
- `tests/test_capture_features.py` 增至 57 例：最近标注的移动/缩放/滚轮调粗细与
  再选中、单击不拖不留空撤销、橡皮擦擦除与整步撤销、下拉定宽与颜色下拉、角标
  悬停动画、`select` 工具下选区平移不被打断

## [v1.10.0] — 2026-11-10

### 新增
- **纯截图升级为完整截图工作流**：松手后不再直接出图，而是进入编辑态，
  提供矩形/椭圆/直线/箭头/画笔/荧光笔/文字/序号/马赛克九种标注工具、
  8 色色盘与屏幕吸管、线宽与字号调节、`Ctrl+Z` 撤销 / `Ctrl+Y` 重做 / 清空。
  标注为烧录语义（画上即合成进像素，不提供单选对象，但可整步撤销）
  （`managers/capture_annotation.py`、`capture_editor.py`、`capture_toolbar.py`、
  `managers/screenshot.py`）
- **框选辅助**：窗口自动识别（悬停高亮、单击选中整个窗口）、跟随光标的
  放大镜与坐标/RGB/HEX 显示、方向键无关的选区平移；复用已有窗口枚举与
  磁吸数据（`managers/capture_magnifier.py`、`managers/screenshot.py`）
- **滚动截图（长截图）**：以选区为固定视口注入滚轮、连续抓帧，用相邻帧底部
  条带做 `TM_SQDIFF_NORMED` 垂直模板匹配求重叠量并拼成长图，到底/无变化/
  达到高度上限自动停止；拼接为纯函数便于离线测试，遮罩关闭时后台任务立即收手
  （`managers/capture_scroll.py`）
- **OCR 取字**：复用内置本地 RapidOCR 按阅读顺序提取图中文字，自动写入
  剪贴板并弹出可编辑结果窗；本地推理不联网，保持纯截图零网络请求的定位
  （`managers/capture_ocr.py`）
- **三条新全局快捷键**：`Ctrl+Alt+F` 全屏截图、`Ctrl+Alt+W` 活动窗口截图、
  `Ctrl+Alt+R` 重复上次区域；各自独立注册且 ID 互不相同，设置页扩成六行并
  校验任意两条不重复，托盘菜单同步新增三个入口
  （`managers/hotkey.py`、`hotkey_native.py`、`window_enum.py`、`main.py`、
  `managers/tray.py`）
- **截图输出增强**：PNG/JPG/WebP、JPG 质量、默认目录、strftime 文件名模板、
  快速保存（不弹文件框）、保存后动作（复制/关闭）；贴图窗口新增右键菜单
  （复制/保存/置顶/透明度）与 `Ctrl+S`（`managers/capture_output.py`、
  `pin_window.py`）
- **`[Capture]` 配置段与设置页「纯截图（不翻译）」分组**：上述参数全部可视化，
  标注颜色/线宽/字号在工具条调整后自动记回配置
  （`config.py`、`config.example.ini`、`main.py`）

### 变更
- `ConfigParser` 关闭 `BasicInterpolation`：文件名模板里的 `%Y%m%d` 等
  strftime 占位符否则会被当成插值语法直接抛 `ValueError`（`config.py`）
- 纯截图不再复用 `OverlayToolbar` 的精简分支，改由 `CaptureToolbar` 接管；
  翻译结果工具条路径不变（`managers/overlay_toolbar.py`、`managers/screenshot.py`）
- 打包配置显式列出新增的 `managers.capture_*` 模块，覆盖 `capture_ocr` /
  `capture_scroll` 的函数级延迟导入（`screenshot-translator.spec`）

### 修复
- **高分屏（150%/200%）保存 JPG 只剩左上角**：铺白底合成时目标图未声明
  设备像素比，截图被缩进四分之一区域（`capture_output.py`）
- **文字标注输入时按 ESC 会丢掉整张截图**：改为只放弃本次输入，标注与选区
  保持不变（`capture_editor.py`、`screenshot.py`）
- **OCR 降级提示被当原文**：模拟引擎/失败文案与判定表不一致，会被送去翻译
  或当成「取字」结果弹窗；统一文案并按前缀判定（`ocr.py`、`mock.py`）
- **滚动截图缺少取消入口、回投失败后热键失效**：遮罩隐藏期间新增可点取消
  横幅，长截图期间截图热键改为取消；回投失败当场作废在途令牌并二次派发，
  三十秒兜底恢复编辑态（`screenshot.py`）
- **文本翻译页换语言时把原文当译文显示**：请求在飞时换语言/改原文，回填
  不再覆盖译文，改为排一次补译并提示（`translate_window.py`）
- **放大镜逐帧整图转换与 LA 模式异常**：改为单像素读取，双通道图统一还原
  为三通道（`capture_magnifier.py`）
- **钉图窗口收不到 ESC/Ctrl+C/Ctrl+S**：补焦点策略，切换置顶后重新抢焦点
  （`pin_window.py`）
- **快捷键重复校验漏判**：`ctrl+alt+z` / `alt+ctrl+z`、`ctrl` / `control`
  等等价写法按解析结果归一化比较（`main.py`）
- **文件名模板可越出保存目录**：清理路径分隔符与 Windows 非法字符；对话框
  里写了不认识的扩展名时按实际编码纠正（`capture_output.py`）
- **并发截图时 OCR 空结果判定串台**：识别异常改为按本次请求局部传递，不再
  写共享实例属性（`ocr.py`）
- **Win32 调用缺签名**：窗口枚举/滚轮注入补 `argtypes`/`restype`，避免
  64 位句柄截断（`window_enum.py`、`capture_scroll.py`）
- **后台异常与回投失败的状态兜底**：装线程异常钩子，测试翻译按钮与更新检查
  加超时复位，避免按钮永久禁用或热键被吞（`main.py`）
- 其他：马赛克改硬边像素块、设置页显示 `BING_REGION` 实际值、必应区域配置
  补文档、`batch(persist=False)` 嵌套显式拒绝、发版 API 加超时。

### 测试
- 新增 `tests/test_capture_features.py`（49 例）：图元绘制、撤销重做与平移快照、
  高分屏合成导出、放大镜取色（含灰度/调色板/LA）、输出格式与模板（含路径
  清理）、滚动拼接端到端与取消、OCR 提示文本过滤、换语言/滚动回投失败/
  热键取消等状态机回归、新快捷键路由、配置迁移与预设选区
- 更新 `tests/test_features.py` 的纯截图用例与遮罩 mock（新增信号、preset 参数）
- `tests/test_config_ui.py` 增补测试按钮 watchdog 与 `BING_REGION` 显示回归

## [v1.9.0] — 2026-11-09

### 新增
- **开机自启动**：设置页"启动行为"新增勾选，写入当前用户注册表 Run 项
  （HKCU，无需管理员权限）。打包态指向 exe，源码态用 `pythonw` 拉起 `main.py`；
  升级覆盖安装后启动时自动把命令校正到当前路径，注册表写入失败会回滚勾选与配置
  并明确告警（`managers/autostart.py`、`config.py`、`main.py`）
- **文本翻译页全局快捷键**：新增默认 `Ctrl+Alt+T`（配置项 `[Hotkey] translate_hotkey`），
  按一次直接打开文本翻译页；设置页快捷键分组扩成三行，任意两条重复会被拦下
  （`managers/hotkey.py`、`managers/hotkey_native.py`、`main.py`、`config.py`）
- **文本翻译自动翻译**：原文输入或粘贴停止约 0.6 秒后自动发起翻译，同一份文本/
  同一目标语言不重复提交；请求进行中继续输入会在结果回来后补译。"翻译"按钮与
  `Ctrl+Enter` 保留（`managers/translate_window.py`）
- **更新推送**：启动约 6 秒后在后台查询 GitHub 最新正式版（`releases/latest`），
  发现新版本弹托盘通知（同一版本只提醒一次）；托盘菜单新增"检查更新"，
  手动检查会弹窗并可打开发布页。设置页新增"启动时检查更新"开关
  （`managers/update_checker.py`、`managers/app_version.py`、`main.py`、
  `managers/tray.py`、`config.py`）。发版脚本在构建前把版本号写入
  `managers/app_version.py`，源码态与打包态读到同一版本

### 变更
- **托盘左键行为统一**：单击与双击都打开文本翻译页（重复点击只置前已打开窗口），
  不再区分"单击截图 / 双击设置"；截图仍可从右键菜单或全局快捷键发起
  （`managers/tray.py`）

## [v1.8.0] — 2026-11-06

### 新增
- **文本翻译页（输入翻译）**：托盘菜单新增"文本翻译"，打开独立的极简页面——
  左侧输入原文、右侧看译文，`Ctrl+Enter` 直接翻译，右上角单独切换目标语言
  （已有译文时切换自动重译），译文只读可选中并支持一键复制。翻译链路复用
  `TranslationManager`，接口、降级与缓存与截图翻译完全一致
  （`managers/translate_window.py`、`main.py`、`managers/tray.py`）
- **纯截图快捷键（不翻译）**：新增全局快捷键 `Ctrl+Alt+Z`（配置项
  `[Hotkey] capture_hotkey`），框选后只展示原图与保存/复制/钉住/关闭的精简工具条，
  不跑 OCR、不发起网络请求；托盘菜单同步新增"仅截图（不翻译）"
  （`managers/hotkey.py`、`managers/hotkey_native.py`、`managers/screenshot.py`、
  `managers/overlay_toolbar.py`、`managers/tray.py`）
- **两条快捷键独立配置与状态**：设置页拆成"翻译快捷键 / 截图快捷键"两行，
  各自显示原生/钩子注册状态；保存时若两者填了同一组合会直接拒绝，避免一次按键
  同时弹出两个遮罩（`main.py`、`config.py`）

### 变更
- **加载态改成小转圈**：截图框选后选区中央不再显示"识别并翻译中…"文字，改为一个
  深色圆盘里旋转的弧；动画定时器只重绘圆盘那一小块，不整屏重画。重译失败后的
  重试同样走这个动画（`managers/screenshot.py`）
- **启动导入精简**：`requests` 从六个翻译 provider 与 `TranslationManager` 的模块级
  导入移到函数内，冷启动不再加载 requests 及其依赖；ONNX Runtime 仍在 Qt 之前导入
  （本机实测顺序反过来会在其初始化阶段直接崩溃）（`managers/providers/*.py`、
  `managers/translation.py`）
- **打包路径兼容 Nuitka**：路径层识别 Nuitka 编译态（模块内 `__compiled__`），
  可写文件仍落 `~/.screenshot-translation`，只读资源取 exe 同目录；provider 自动
  发现扫不到 `.py` 时按内置清单显式导入，Nuitka 产物不再出现"一个 provider 都没有"
  （`managers/app_paths.py`、`managers/provider_common.py`）

## [v1.7.0] — 2026-11-03

### 新增
- **本地 OCR 换成 RapidOCR（ONNX Runtime 进程内推理）**：内置 PP-OCRv6 检测/识别/
  方向分类模型（约 30MB），装完即可断网识别，不再依赖系统安装 Tesseract，也不需要
  安装时额外下载组件。新 provider 返回行级四点坐标供就地覆盖；置信度阈值进入配置
  （`rapidocr_score_threshold`，默认 0.5），低于阈值的误检行不送翻译；引擎懒加载并
  复用单例，构造与推理各加锁串行化（`managers/ocr_providers/rapidocr.py`）
- **安装包自带识别模型**：`screenshot-translator.spec` 收集 `rapidocr` 的模型与默认
  配置，安装器只装 onedir 本体；Setup 从"联网下载 85MB 组件"变成离线安装
  （`scripts/setup.iss`）
- **结果态继续拖动调整选区**：框选松开鼠标立即开始 OCR 与翻译，不再需要二次确认；
  结果出来后选区四角/四边仍显示手柄，拖动时预览冻结画面，**松开鼠标即按新范围重新
  识别翻译**；按住内部可整体平移，拖过对边会停住不翻转，点击选区外开始新框选，
  宽度不足 2px 的误触恢复原范围（`managers/screenshot.py`）
- **工具条新增六个图标操作**：提取原文/译文文本到剪贴板、保存原图/译图、复制原图/译图
  到剪贴板；图标为程序化矢量图（文档/软盘/双页），右下角用透明底白字区分"原/译"，
  按钮无文字、带完整悬停提示与无障碍名，窄屏时按优先级自动折叠
  （`managers/overlay_toolbar.py`、`managers/vector_icons.py`）
- **复制成功自动关闭遮罩**：提取原文/译文、复制原图/译图（含 Ctrl+C 复制结果）写入
  剪贴板成功后遮罩立即收起；写入失败时保持打开，方便重试（`managers/screenshot.py`）

### 变更
- **界面固定浅色，移除主题设置**：删除设置页“外观”分组与太阳/月亮图标、
  `[UI] theme` 配置项及其迁移逻辑、双主题 QSS 与主题 API；启动即应用统一的
  浅色调色板（`main.py`、`managers/styles.py`、`config.py`、`config.example.ini`）
- **OCR 引擎固定为本地 RapidOCR**：移除设置页的引擎选择与服务/密钥输入框，
  `OCRManager` 写死 `rapidocr`；`mock` 仅作组件异常时内部兜底，不再对用户暴露
  （`main.py`、`managers/ocr.py`、`config.py`、`config.example.ini`）
- **目标语言收窄为中文 / 英语**：语言表、微软语种映射与配置迁移同步收敛，
  旧配置里的其它目标语言启动时归位到 `zh`（`managers/providers/base.py`、`config.py`）
- **旧配置自动迁移**：`ocr_type=tesseract` 改为 `rapidocr`，移除已无实现的
  `tesseract_langs` 与 `llm_*` 配置，补齐 `rapidocr_score_threshold`
  （`config.py`）
- **打包裁剪**：恢复收集 numpy（OCR 必需），移除 OpenCV 视频后端（约 29MB）与
  示例数据、Qt 的 ANGLE/软件 OpenGL/数据库/SVG/TIFF/WebP 组件，显式排除
  Paddle/PyTorch/OpenVINO/MNN 分支与 pyOpenSSL 相关依赖；安装器改用
  `lzma2/ultra64` 压缩。实测 onedir 约 248MB、Setup.exe 约 83MB
  （`screenshot-translator.spec`、`scripts/setup.iss`）
- **依赖清单更新**：去掉 pytesseract/pyautogui/pygetwindow/pyrect，加入
  rapidocr/onnxruntime/opencv-python-headless/numpy（`requirements.txt`）

### 移除
- **设置窗口右上角的“？”按钮**：去掉 `Qt.WindowContextHelpButtonHint`，
  标题栏只保留最小化/关闭（`main.py`）
- **大模型（LLM）翻译**：删除 provider、配置项与界面映射，翻译链路只保留
  Edge/谷歌/LibreTranslate/必应/百度/有道（`managers/providers/llm.py` 等）
- **Tesseract 及其下载链路**：删除本地 provider、`setup_ocr.py`、
  `collect_ocr_bundle.py`、`make_release_package.py`，安装器的下载任务/校验解压
  逻辑与发版脚本的 OCR 附件上传、就绪哨兵一并移除；发版只上传 Setup.exe
  （`scripts/publish_release.py`、`managers/app_paths.py`）
- **百度云 OCR provider**：删除 `managers/ocr_providers/baidu_cloud.py` 与配置项、
  界面映射和环境变量读取，OCR 注册表收敛为 `rapidocr` + 内部 `mock`
  （`tests/test_ocr_providers.py` 同步改为只覆盖本地引擎）

### 修复
- **PyQt5 之后导入 onnxruntime 会让进程直接消失**：本机组合（Python 3.14 +
  PyQt5 5.15.10 + onnxruntime 1.31）先加载 QtCore 再导入 onnxruntime 会在模块
  初始化阶段访问冲突，既让全量测试中途崩掉，也让 PyInstaller 的隔离导入子进程
  与冻结后的 exe 无法启动。现在源码入口、冻结进程运行时钩子、构建期隔离子进程三处
  都保证 onnxruntime 先于 Qt 加载（`main.py`、`scripts/rt_preload_onnx.py`、
  `scripts/pyi_preload/sitecustomize.py`、`screenshot-translator.spec`）
- 回归测试改为适配 RapidOCR 的 `boxes/txts/scores` 返回对象（假引擎覆盖行块、
  阈值过滤、BGR 通道与空结果定案）；就地覆盖的像素对齐断言改为"检测框须盖住
  字迹且四边留白不超过行高 30%"——RapidOCR 检测框自带约 14% 留白，原先按
  Tesseract 紧框定的 ±2px 不再适用；新增断言安装器与发版脚本不再残留 OCR 下载链
- **发版脚本把构建日志写到 stderr，自动化会把成功判成失败**：PyInstaller/iscc 的
  进度与 INFO 日志都在 stderr，调用方常整条命令 `2>&1`（PowerShell 会把 stderr
  变成错误记录），v1.6.0 发版实测跑完仍被报成 `exit code 1`。`run()` 现在把子进程
  stderr 并入 stdout（直通分支 `stderr=STDOUT`、收输出分支本就合并），脚本自身告警
  也改走 stdout，并开启行缓冲让进度行与子进程输出顺序一致
  （`scripts/publish_release.py`）；补一条回归断言两条分支都把 stderr 收进 stdout

## [v1.6.0] — 2026-10-26

### 修复
- **高分屏上保存/钉住的结果图只剩左上角**：结果图先 `setDevicePixelRatio` 再按物理
  像素绘制，而设了倍率的 QPixmap 上 QPainter 的坐标系是逻辑像素（= 物理 / 倍率），
  于是内容被放大倍率倍、只有左上 `1/倍率²` 落在图内；150% 屏上保存出的 PNG 与
  钉住的浮窗都只剩原选区左上部分。改为绘制完成后再声明倍率
  （`managers/screenshot.py` 的 `_render_result_pixmap`），并补一条看像素的回归
  （原来只断言倍率与尺寸，正是这个洞让问题漏了网）
- **升级安装会重下 85MB OCR 组件**：`[UninstallDelete]` 在卸载时清掉
  `resources\tesseract`、`tessdata` 与 `ocr-version.txt`，而 Inno 覆盖安装会先跑
  旧版卸载程序，于是每次升级都重新下载、`ShouldFetchOcr` 的同标签跳过彻底失效。
  卸载清单只保留"空了才收壳"的 `dirifempty`（`scripts/setup.iss`）；组件改为
  卸载后保留，需要清理时手工删用户目录
- **必应翻译指向已下线的旧端点**：`api.bing.microsofttranslator.com/v3` 是 2018 年
  的旧接口，改为 Azure Translator v3 官方端点，并新增"区域"配置项——区域/多服务
  资源不带 `Ocp-Apim-Subscription-Region` 一律 401，未填区域时把 401 翻译成
  可照做的中文提示（`managers/providers/bing.py`）
- **线程池收尾等待的竞态**：完成回调在 worker 线程直接 `discard` 记账集合，而
  `wait_pending` 在锁内复制集合，退出时并发会抛 "Set changed size during
  iteration"。回调改为持锁的 `_forget`（`managers/thread_pool.py`）
- **云端 OCR 不守整链时限**：百度云 OCR 用裸 `timeout`（30 秒）且管理器从未把
  deadline 下发给 provider，令牌重试 + 两次请求可把 40 秒的整链时限拖到数分钟。
  `_recognize_via`/`_recognize_blocks_via` 现在把 deadline 写进 provider，
  云端改用 `_http_timeout()` 按剩余预算夹取；同一 provider 的 HTTP 调用加锁
  （Session 非线程安全）（`managers/ocr.py`、`managers/ocr_providers/baidu_cloud.py`）
- **"测试翻译"失败会永久禁用按钮**：`thread_pool_manager.submit()` 返回 None 时
  没有任何线程回填结果，按钮一直停在"测试中…"。现在当场复原并提示可重试
  （`main.py`）
- **空识别结果的判定会串台**：`_last_error`/`_last_error_provider` 是两个截图请求
  共享的实例属性，并发时"图里没字"的定案判定可能读到另一次请求的异常类型。
  错误与引擎改为随本次调用返回，`_empty_result_is_final()` 接受显式参数
  （无参调用仍读属性，兼容旧调用方）（`managers/ocr.py`）
- **切换 API/OCR 类型丢未保存输入**：点开下拉看看别的类型，回来时表单已被重建。
  切换前把当前输入存成草稿、切回来恢复，保存成功后清空草稿（`main.py`）
- **"测试翻译"顺手改掉遮罩参数**：`_save_form_fields(persist=False)` 也写入
  `snap_threshold`/`dim_opacity`，内存值立刻影响下一次截图。遮罩参数改为只在
  真正保存时写入（`main.py`）
- **云端 OCR 密钥无法用环境变量注入**：`[OCR]` 段的 API Key/Secret Key 原先只能
  明文落盘且会被界面回写。新增 `is_env_ocr_secret()`/环境变量覆盖
  （`BAIDU_OCR_API_KEY`/`BAIDU_OCR_SECRET_KEY`），界面标出来源、未改动则跳过
  写盘，与翻译密钥策略一致（`config.py`、`main.py`）
- **保存时快捷键注册异常导致提示与实际不符**：`set_hotkey()` 抛异常会穿出批量
  上下文，用户看到"保存配置失败"，而其他配置其实已经落盘。现在就地接住异常，
  走"快捷键无效"的专用提示与回滚（`main.py`）
- 次要：重试器 `max_attempts<=0` 抛 `raise None` 的 TypeError 改为明确错误；
  `ErrorHandler.handle_error` 对非异常入参不再拼畸形 `exc_info`；
  `setup_ocr.py` 同时给 `--local`/`--release` 时报冲突而不是静默选本地；
  发版脚本 gitee 镜像推送失败时不再误报"已镜像推送"（`managers/retry_handler.py`、
  `managers/error_handler.py`、`scripts/setup_ocr.py`、`scripts/publish_release.py`）

### 变更
- **翻译连接会话按线程隔离**：共享的 `requests.Session` 被并行块翻译与配置页
  测试从多个 worker 线程同时使用（requests 不保证线程安全）。改为每线程一条、
  退出统一关闭，既消除竞态又保留连接复用（`managers/translation.py`）
- **发布渠道从 Gitee 切换到 GitHub**：主仓库改为
  `github.com/lingfeng983/screenshot-translation`（origin），Gitee 降级为镜像远程
  （`git push gitee` 存档，不影响发版）。发版脚本 `scripts/publish_release.py`
  改调 GitHub API（令牌取 `GITHUB_TOKEN` 环境变量，否则从 git credential
  manager 读 Windows 凭证管理器里 github.com 的凭证，不再依赖 `.gitee_token`
  文件）；安装包内 OCR 组件的内置下载地址与源码端 `scripts/setup_ocr.py` 的
  下载源同步指向 GitHub Release，`setup_ocr.py` 不带参数时经 `latest/download`
  取最新版附件

## [v1.5.0] — 2026-10-11

### 修复
- **译文模式用错了字号**：`painter.setFont(font)` 原先只写在双语分支里（画完原文行
  之后才复位），纯译文一次都没调用；折行与行高按 `fit_text` 缩排后的字号算，落笔却
  用画布当前字体，字号一大就只剩每行的上半截（`managers/result_render.py`，回归测试
  `test_translated_mode_paints_with_fitted_font`）
- **磁吸把物理坐标当逻辑坐标用**：`GetWindowRect` 给的是物理像素绝对坐标，而吸附线、
  屏幕边界全是 Qt 逻辑坐标，以前只减了逻辑桌面原点。150% 屏上吸附位置整体偏掉三分之一，
  窗口右边/下边还会被 `r < screen_width` 判成"超出屏幕"而永久丢弃（那条边根本吸不上）。
  改为按抓拍倍率换算后再减原点（`managers/screenshot.py` 的 `_window_rects_local`）
- **钉住的图比原选区大**：结果图按物理像素合成，`QPixmap.width()` 也是物理像素，
  钉窗却用它直接 `resize`（逻辑坐标）——高分屏上钉出来大一半，滚轮缩放同样偏。现在
  结果图声明 `devicePixelRatio`，钉窗按"物理像素 ÷ 倍率"定基准尺寸
  （`managers/screenshot.py`、`managers/pin_window.py`）
- **等结果期间的误触会白跑一趟**：结果没回来前 `_result` 还是 None，小拖拽走的是
  "取消截图"分支——遮罩一关就把在途请求一起取消，用户白等几秒网络。现在加载中的
  误触保持加载画面不动（`_confirm_selection`），同时删掉那个永远进不去的双击确认
  （第一次单击的 release 已经确认过了，双击到达时 `is_selecting` 早就是 False）
- **后台任务提交失败时遮罩卡在"识别并翻译中"**：`thread_pool_manager.submit()` 返回
  None 表示没有任何 worker 会来回投结果，三个调用点都没接。现在统一走
  `_submit_or_fail`，当场给出"请按 R 重试"的可重试提示
- **方向键微调可以把选区整个推出屏幕**：鼠标拖拽有天然边界，键盘没有；越界后按 Enter
  只能裁出一个空选区。微调后按桌面尺寸夹回端点
- **横纵倍率不等时选区内容与暗角错位**：`_draw_frozen_region` 无论何种倍率都 1:1 贴图，
  与 `_draw_frozen_screen` 的分支不一致；改为同样按遮罩整幅贴回
- **线程池记账漏摘 future**：`add` 与 `add_done_callback` 之间任务跑完时，回调先 discard、
  随后 add 把一个已结束的 future 永久留在 `_pending`，退出等待每次都要带着它们。提交与
  记账挪进同一把锁
- **工具条选完语言后快捷键全灭**：下拉是独立顶层窗口，可能不把键盘焦点还给遮罩，
  ESC/T/R/Ctrl+C 就此失灵；`activated` 之后显式 `activateWindow()` 归位
- 窗口磁吸枚举里 `_collect_host` 没有逐窗兜异常，一个窗口查不到属性会让整轮枚举一起
  失败（`managers/window_enum.py`）
- **百度翻译按字数切块，实际限制是字节**：单次请求 6000 字节，纯 ASCII 时 4500 字
  没问题，中文一片就超限、整段请求被拒。`_chunk_text` 增加 `max_bytes`，按 UTF-8
  字节预算切且绝不把多字节字符劈成两半（`managers/provider_common.py`、
  `managers/providers/baidu.py`）
- **瞬时业务码集合写错**：百度把 `58000` 客户端IP非法、`58001` 语种不支持、`58002`
  服务已关闭当成可重试，官方只对 `52001` 超时、`52002` 系统错误、`54003` 频率受限、
  `54005` 长 query 频繁给了"重试"的处置；有道原先记的是 `105`（不支持的签名类型）
  与 `200`（表里根本没有这个码），而明写"请稍后访问"的 `411/412` 没收录。结果是
  确定性错误原地重试烧预算，真能恢复的错误直接放弃
- **空译文被当成翻译成功**：`_translate_via` 以前只分"有没有返回值"，各家接口给出
  空串时它照样贴上原文并写进缓存，用户看到一块空白。现在空串不算成功、缓存空串算
  未命中，整条链只给出空白时改走可重试的失败卡片（`managers/translation.py`）
- **免费降级把刚试过的引擎再跑一遍**：主 API 或兜底 API 本身就可能配成 edge/google
  免费接口，降级列表不去重，于是同一次翻译对同一个挂掉的服务再请求一次，白烧时限
- **微软系语言码表两份各写各的**：bing 与 edge 简繁体映射重复且已经漂移，合并为
  `providers/base.MICROSOFT_LANG_MAP`
- **接口回 HTML 时异常类型被抹平**：网关错误页回 200 + 非 JSON，`.json()` 抛出的
  `ValueError` 冒到上层变成"未知错误"；edge 的响应结构假设（非 list、缺
  translations）还会直接 `TypeError`。现在统一归成可重试的引擎不可用，LLM 的
  `200 + {"error": …}` 归成明确拒绝不再重试
- **剩余时限全给读超时**：链上只剩 1 秒时以前仍按 5 秒连接超时去撞连不上的主机，
  预算烧光后面的引擎一步没走。现在连接与读取按剩余时间各自夹取
- **日志脱敏拦不住调用栈**：脱敏做成 handler 的 Filter，而 Filter 跑在
  `Formatter.format()` 之前，看不见 `logger.exception` 那写现渲染出来的
  `exc_text`——各家 provider 的异常字符串带着完整请求 URL，签名参数与
  `access_token` 就在 query 里，照样原样进日志文件。改为 `_RedactingFormatter`
  在格式化之后统一抹（`main.py`）
- **日志目录建不出来时整个程序起不来**：`_setup_logging` 在模块导入期就跑，
  `RotatingFileHandler` 抛出的 `OSError` 没人接；数据目录连兜底 TEMP 都创建失败
  （只读介质、权限收紧的环境）时等于连启动都做不到。文件 handler 失败降级成纯
  控制台并留一行提示，`app_paths.data_dir` 两级 `makedirs` 各自兜住
- **`sys.excepthook` 里的崩溃只留下一行 "NoneType: None"**：那条路上没有活动异常，
  `traceback.format_exc()` 拿不到任何东西，真正的栈是 hook 的参数却被丢掉。
  `handle_error` 增加 `tb` 形参并以三元组 `exc_info` 记录
- **打开设置/启动截图失败时的 `traceback.print_exc()`**：打包后没有控制台，stderr
  那路等于什么都没留，改记进日志
- **构建失败的半个设置窗口被缓存成可用实例**：`ConfigWindow.__init__` 把整个
  `_init_ui` 包在 try 里吞掉异常，主程序随后存下的是缺控件的空壳，之后每次
  "打开设置"都只是 `show` 它。现在构造异常照冒，主程序改成"先建好再缓存"
- **点"测试翻译"就替用户写了一次 config.ini**：测试按钮走的是完整
  `_save_form_fields()`，刚粘进去还没想好的密钥、语言组合当场落盘。批量上下文
  增加 `persist=False`，只让表单值在内存生效
- **环境变量注入的密钥被回写进明文配置**：读取侧一直优先环境变量，界面又把那个值
  显示出来，点保存就把它写进了随包分发、可被读到的 `config.ini`。现在界面标出
  "值来自环境变量"，用户没重打就跳过写入，显式改过的值才按普通字段保存
- **写盘失败被兜成日志，界面照旧弹"保存成功"**：一处磁盘问题不该让设置窗口崩掉，
  但用户必须知道这次没存上。`_write_config` 返回是否成功并置 `write_ok`，失败时
  保留"待落盘"标记（下一次保存连带重写），设置界面改弹"配置未能写入"
- **损坏的配置修好后仍整段整段缺键**：半截解析会留下几个"存在但缺键"的段，而各段
  默认值填充器见段即跳。现在先扔掉半成品再填默认值，并保留一份 `.bak` 供查回原值
- **快捷键注册失败后输入框留着刚打的组合**：配置里生效的还是旧键，界面却显示成新
  的。现在回滚输入框并刷新状态行，另弹"快捷键无效"说明其他配置已保存
- **缓存原子写的临时文件用固定名**：多实例共用同一个 `.tmp` 会互相顶替，临时名带上
  进程与线程标识
- **百度OCR的业务码集合存成了整数**：分类处比的是 `str(error_code)`，int 集合永远
  匹配不上——"清令牌再来一次"这条恢复路径从来没走过，百度明确要求重试的服务侧偶发
  错误（`17/18/2163xx`）也被当成确定性失败直接降级（`managers/ocr_providers/baidu_cloud.py`）
- **重载配置不关被淘汰的 OCR provider**：云端引擎持有 `requests.Session`，只从缓存
  字典里摘掉就得等 GC 才回收套接字，用户每点一次保存漏一份连接池；新增
  `OCRManager.close_providers()`（摘除在锁内、关闭在锁外），退出清理也一并调用
- **provider 自己又造了一份 Session**：`BaiduOCRProvider.__init__` 在基类建好并记账
  之后覆盖 `self.session`，前一份立刻无人认领而 `close()` 只关得到后一份
- **细长条选区的坐标按同一个系数回乘**：短边低于接口下限（例如 10x1000 的行距截图）
  时会被顶到下限，两轴实际缩放比不同；原来只按宽算一个系数并同时用于 x/y，行高与
  top 整体失真，就地覆盖的译文框子贴歪。现在返回 `(x, y)` 两个系数，取整也从
  `int()` 改 `round()`
- **图片压不进接口限制时报成配置问题**：新增 `ProviderDataError`（同属"重试无用"），
  文案指向"缩小选区"而不是让用户去检查密钥
- **令牌缓存的清理不设防**：`self._access_token = None` 与取令牌不同锁，并发识别时
  可能抹掉另一线程刚取回的新令牌（令牌接口自身也限频），现在持锁清理并连过期时间
  一起归零
- **`VkKeyScanW` 没声明返回类型**：ctypes 默认按 `c_int` 取，而它返回 SHORT，键位表
  查不到时的 `-1` 被读成 `0xFFFF`，`scan != -1` 因此成立，程序拿 `0xFF` 这个根本不
  存在的虚拟键码去注册热键——注册"成功"，那个键却永远按不出来
- **热键注册半途失败会漏掉系统热键**：`_registered` 要等事件过滤器装好才置位，中间
  任何异常都走 `unregister()`，而它见 `_registered` 是 False 就放过——热键永久留在
  系统表里，之后每次注册都撞"已被其它程序占用"
- **单实例句柄被截断成 32 位**：`CloseHandle` 没声明 `argtypes`，`CreateMutexW` 返回的
  64 位指针按 C int 传，高位被砍掉，关的其实是个无效值；每次"程序已在运行"的那次
  启动都漏一个真句柄。关闭调用也补进 try（守卫失灵不该让启动崩掉）
- **没定位到 tessdata 时把空串写进 `TESSDATA_PREFIX`**：空前缀让 tesseract 去找
  `/eng.traineddata`（相对当前工作目录），而什么都不设时它用的是 exe 自带的默认目录
  ——探测失败时设空串等于把一个本来能用的引擎判死
- **安装包有没有编进 OCR 内置下载，事前看不出来**：`[Files]` 里的 download 条目是
  条件编译的，编译期三元组缺一项就是"未就绪"分支，产物同名、编得过，只有装机勾了
  OCR 才在用户机器上中止。现在 `setup.iss` 把结论打成 ASCII 哨兵
  （`OCRDownloadReady=1/0 reason=…`），`publish_release.py` 收走 iscc 输出并校验，
  未就绪直接中止发版
- **同名旧附件删不掉却报发版成功**：`upload_attachment` 对 DELETE 的任意 HTTP 错误
  只打警告。装填端按附件名取件，同名两份就可能取到旧的那份，每台机器都过不了
  SHA256 校验。现在 404 视为已不存在、其余错误点名附件与原因后让整条命令失败
- **tag 已存在就不再校验它指向哪**：脚本随后在这个 tag 上发 Release 并挂本次构建的
  附件，tag 指到别的提交等于发出去的安装包和页面上的源码对不上。现在指向不一致时
  中止（不擅自 `--force`，移动 tag 由人决定），并在报错里给出 `--only-release` 出路
- **OCR 最小集漏掉 `tessdata/tessconfigs`**：顶层 `listdir` 见目录就跳，只有 configs
  被单独救回来；配置目录改按目录名递归收集，子目录也一并带上

### 测试
- 脚本运行器不再手抄用例名单：`tests/_runner.py` 按模块命名空间发现无参用例、
  需要 fixture 的列出名字，`test_features.py` 此前就是这么静默漏跑九条
- 三个测试文件里注册 fake provider 的用例改用 `try/finally` 注销：断言一失败 fake
  就常驻进程级注册表，后续用例会挂在不相干的断言上
- 新增五组回归：OCR 最小集收配置目录、发版脚本校验内置下载哨兵、tag 指向校验、
  同名旧附件清理失败语义、脚本运行器的用例发现
- 新增七组回归：译文绘制字号、磁吸坐标换算、结果图像素倍率与钉窗尺寸、加载期误触
  不关遮罩、方向键微调越界、后台任务提交失败的提示、线程池记账不泄漏
- 新增七组回归：百度语言码与字节上限、业务码可重试分类、空译文不算成功、免费降级
  跳过已试引擎、bing 复用微软语言码、非 JSON 响应归类、剩余时限分配；
  `tests/test_translation_providers.py` 的脚本运行器补齐全部用例
- 新增十二组回归：日志脱敏覆盖调用栈、日志不可写时降级为控制台、异常钩子保留真实
  调用栈、构建失败的设置窗口不被缓存、测试按钮不写配置文件、环境变量密钥不落明文、
  写盘失败点名告警、损坏配置修复后键位齐全、`batch(persist=False)` 不落盘且不留
  待写标记、缓存临时名唯一、数据目录不可写时不抛、setter 缺段自动补建；
  `tests/test_config_ui.py` 补"副作用与生命周期""日志与降级"两节
- 新增十组回归：重载配置关闭旧 provider、细长条选区的各轴回乘、行块按轴换算、超限
  图片的数据类错误、令牌清理持锁、业务码集合的字符串类型、连接会话归属与关闭、
  热键注册半途失败的回滚、`VkKeyScanW` 签名声明、空前缀不导出；
  `tests/test_ocr_providers.py` 的脚本运行器补齐全部用例

## [v1.4.0] — 2026-10-11

### 新增
- **同一时间只允许一个实例**：`managers/single_instance.py` 用命名互斥体
  `Local\ScreenshotTranslator.SingleInstance` 占位，重复启动时弹一句"已经在运行
  中，请用托盘图标或 Alt+Z"然后直接退出——多开会出现两套托盘图标、两个全局热键
  抢同一组合，而且第二个实例的写盘会把第一个的缓存与配置顶掉。退出走的是
  `logging.shutdown()` + 直接结束进程，不落翻译缓存（这进程什么都没读过，落盘
  只会把正在跑的那个实例写好的 `translation_cache.json` 覆盖成空表）。联调或
  测试要故意多开时设 `ST_ALLOW_MULTI_INSTANCE=1`
- **打开设置就能看到快捷键到底注册上了没有**：以前被别的程序占用时界面一切正常，
  只有按键没反应才知道坏了。现在快捷键分组里多一行状态：占用时红字写明是
  "系统注册失败，已改用键盘钩子兜底"还是"当前未注册"，并给出释放占用的方向；
  注册成功则写明走系统投递还是钩子。开窗、改组合、点保存都会刷新这一行

### 修复
- **改一次设置就崩溃**：配置文件里缺 `[Translation]`/`[Hotkey]`/`[Startup]`
  任一段时（老文件或手改过的文件都很常见），点“保存”会让对应 setter 抛
  `NoSectionError`。现在启动时六段逐个补齐，setter 也自带缺段补建
- **快捷键升级后彻底失灵**：看门狗线程里直接调 `RegisterHotKey(None, …)`
  会把 WM_HOTKEY 投给不泵消息的看门狗线程，注册“成功”却永远收不到按键，
  同时兜底的键盘钩子已被摘掉。升级动作改回 Qt 主线程执行
- `Startup.minimize_to_tray` 写成非法布尔值时不再抛 `ValueError`（回退默认
  `true`），配置落盘的临时文件改为进程+线程唯一命名，权限收紧移到替换之前
- **OCR 子进程无上限挂死**：pytesseract 的 `timeout` 参数此前没传，引擎卡在
  训练数据/异常图像上会让整条识别链一直转。现在每次识别有 60 秒硬上限，超时
  后子进程被杀掉并抛 `ProviderTimeoutError`（不可重试，直接降级到下一引擎）
- **引擎缺失时报“未识别到文本”**：Tesseract 可执行文件或训练数据不在位时，
  错误信息现在明确指向「用安装包重新安装并勾选下载 OCR 离线识别组件」并给出
  组件目录，同时按配置的语种逐个校验 `.traineddata` 是否齐备
- **exe 与 tessdata 版本错配**：可执行文件和训练数据此前各自独立探测，可能
  一个是 `resources\` 里下载的、另一个是系统安装的；现在以选中的 exe 为准，
  优先用它同级的 tessdata
- **密钥泄漏到日志**：百度 OCR 的 `access_token`、`api_key`、`secret_key`
  原先拼在 URL query 里，异常文本和 requests 日志会把它写进日志文件。凭证改为
  表单字段提交，并在根 logger 上加过滤器，凡是日志里的带 query URL 一律截断
  成 `https://host/path?…`；翻译侧的签名 URL 同样受益
- **百度错误码分类**：令牌失效（2160xx）自动刷新重取一次；限流/额度类
  （17/18/2163xx）保留原始文本；图像超尺寸（4MB、长边 4096、短边 15）先在本地
  等比降采样再上传，并把返回坐标按同一比例还原回原图
- **provider 构造与令牌刷新的竞态**：多线程（多选区并发翻译）同时首次构造
  provider 或同时刷新 access_token 会重复初始化/重复请求令牌，现在分别加锁
- **“空区域”白跑两轮**：识别为空时的短路判定原先只看当前配置的引擎，
  云端配置 + 本地实际尝试的组合会误判为可重试，把整条降级链再跑一遍。现在按
  真正跑过的那次结果定案
- `_read_config` 不再静默吞掉配置读取异常（`MissingSectionHeaderError` 等会
  留下日志），翻译/OCR 的失败文案统一收敛为限定长度的真实异常摘要
- **翻译最坏等上几分钟**：整条降级链现在共用一个时限（默认 25 秒，截图流程
  给 40 秒），到点直接返回失败文本并跳过剩余引擎。单次请求的超时也从
  “一个 30 秒数字”改成 (连接 5 秒, 读取 10 秒) 并按剩余预算夹取——requests 的
  超时算的是每次 socket 操作，慢接口靠不断续命地读能把一级降级拖到分钟级，
  预算只剩 2 秒时不会再给 10 秒读超时
- **接口明确拒绝还在重试**：HTTP 4xx（408/425/429 与 5xx 除外）以及百度/有道
  的鉴权、额度、参数类错误码统一归为不可重试的 `ProviderRejectedError`，
  立刻降级到下一个引擎；只有 5xx、限流与传输层失败算 `ProviderUnavailableError`
  走退避。密钥填错不再把整条链的退避时间等完
- **关掉遮罩还在烧额度**：每次“选区 → 识别 → 翻译”都带一个取消令牌（取消信号
  + 整体时限），重新框选、按 R 重试、切换语言都会让在途请求收手，遮罩关闭时
  立即中止；退避等待改用 `Event.wait` 并可被时限截断，不再睡满整段
- **缓存记错服务方**：译文此前记在“配置的引擎”名下，主引擎坏掉期间兜底引擎的
  译文会顶着主引擎的名字被长期复用。现在按真正出译文的那个引擎记账，读取沿
  降级链的引擎名依次查（否则主引擎故障期同一句话每次 miss、每次重跑整条链）；
  空串译文也算命中，不再每帧重问一次
- **provider 把异常类型抹平**：`except Exception: raise Exception(...)` 会丢掉
  重试判定所需的具体类型（Edge 免费接口最明显）。现在只归一传输层异常，其余
  原样上抛；响应不是合法 JSON（网关返回 HTML）单独按可重试处理
- **签名凭证进了 URL**：百度/有道翻译原先用 GET 把 `appid`/`appKey`、`salt`、
  `sign` 全拼在 query 上，异常文本与各级代理的访问日志都会带上。改为 POST
  表单体提交
- **LLM 翻译长文本**：整段一次请求容易顶到上下文上限、且失败即全失败，现在按
  2000 字分块逐次请求（读超时放宽到 30 秒）；待译文本用 `<text_to_translate>`
  定界，system 提示明确这段是数据不是指令，定界符本身出现在原文里时替换成同形
  字符，避免截图内容把模型指令冲掉。LibreTranslate 同样补上此前缺失的分块
- 退出清理里释放翻译链路复用的连接池（`translation_manager.close()`）
- **点退出要等近一分半**：清理做完后进程迟迟不走，根因是解释器收尾阶段会
  无条件 join 线程池的工作线程（`concurrent.futures` 自 3.9 起把它们设成
  非 daemon 并注册退出等待），而 worker 可能正卡在一次网络读上，实测最久约
  90 秒。现在清理阶段最多等在飞任务 1.5 秒，随后把翻译缓存与日志落盘、
  刷新 handler，再直接结束进程
- **关闭线程池会卡住提交**：`shutdown()` 原先持着提交锁等 worker 结束，这期间
  任何 `submit()` 都被一起卡住。现在锁内只摘执行器引用，等待挪到锁外，并新增
  按超时收尾的 `wait_pending()`（不再靠私有属性数线程）
- **托盘点“退出”没反应**：菜单回调跑在 pystray 自己的线程里，在那里直接调
  `QApplication.quit()` 只是给主线程置个标志，事件循环仍在睡，要等下一个事件
  才被带走。现在把退出动作投递回 Qt 主线程执行
- **遮罩在场时弹错误框**：截图遮罩是全屏置顶窗口，其上再弹模态框会把用户卡在
  “遮罩关不掉、框也看不见”的位置（离线测试里表现为整条流程直接挂死）。遮罩
  显示期间错误只记日志、由遮罩内的结果区展示，遮罩释放后恢复弹窗；退出清理
  期间永久禁框，避免迟到的错误框挡住退出
- 截图流程、线程池与清理失败路径改用 `logger.exception`：打包后没有 stderr，
  只打到控制台的堆栈等于没打
- **选区右下角少裁一像素**：QRect 的 `right()/bottom()` 是闭区间
  （= left+width-1），Pillow 的裁剪框右下沿却是开区间，拿前者当后者用，
  首尾字符各被切掉一列/一行；高分屏下按物理像素算，缺的不止一像素。
  裁剪框改用 `left+width`、`top+height`，换算后落不到有效像素时直接取消
- **行块坐标只用横向倍率**：抓拍图的横纵倍率可以不同（DPI 缩放信息缺失时
  实测会不一致），纵向跟着横向一起除会让行块整体压扁/拉长，就地覆盖的译文
  与原文错位。`to_logical_blocks`、取色、绘制范围与冻结图铺底全部改为
  横纵各自换算；倍率不等时按目标矩形贴图（`QPixmap` 的 devicePixelRatio
  只支持单个标量，没法分轴）
- **翻译失败标记被当译文贴上原文**：降级链全失败时返回的是
  `[翻译失败 …] 原文`，它只有“一行”，单行选区正好按行对齐通过，用户看到的
  就是一行像译文的报错。现在按行对齐、逐块兜底都会把它剔成空串，
  整段一条译文都没有时改走可重试的失败卡片
- **绘制期异常静默带走进程**：`paintEvent` 里抛出的 Python 异常 Qt 不接，
  进程直接结束且没有栈。现在画布创建失败就跳帧并记日志，绘制主体统一
  由 `paintEvent` 兜住（原来只在结果绘制外裹了一层 try）
- **复制会冻住界面**：剪贴板被别的程序占用时写入静默失败，此前的校验重试
  用 `time.sleep`，最坏把全屏遮罩卡住 200 毫秒（叠上 Qt 内部重试接近 1 秒）。
  新增 `set_text_later`/`set_pixmap_later`：首次立即写，后续间隔交给
  `QTimer`，复制与钉图窗口的 Ctrl+C 都改走这条非阻塞通道
- **窄选区被磁吸压成 0 宽**：左右（或上下）两边可能吸到同一条参考线，
  四边各自独立吸附会把选区挤没。现在同轴两边吸完再校验尺寸，不合格整轴
  不采纳，也不再报告那条参考线
- **工具条按钮省得回不来**：`fit_width` 逐级隐藏时把 `_trimmable` 弹空了，
  第一次窄选区省掉的语言下拉/钉住/保存/重译，在后面的宽选区里永远消失。
  改为每次先全部放回再按当前宽度重算
- **没保存也换了主题**：设置窗口下拉一改就预览（改的是进程级 stylesheet），
  直接关窗则界面一直顶着预览主题跑，与配置里的值不一致。关窗时若预览值
  与已落盘值不同就恢复回去
- **安装 OCR 组件时弹出控制台窗口**：装填阶段用 `Exec` 拉起 powershell 跑
  `scripts/fetch_ocr.ps1`，那个窗口既挡在向导前面、进度也只在窗口里。现在下载、
  SHA256 校验、解压整个交给 Setup 自己完成（`[Files]` 的 `download` + `Hash` +
  `extractarchive`，配 `[Setup]` 的 `ArchiveExtraction=auto`），全程不起外部进程，
  进度条就在向导里；`fetch_ocr.ps1` 随之删除，同一标签已装过仍按
  `ocr-version.txt` 跳过重复下载（老脚本写的带 CRLF 标记也能识别）
- **分组标题贴在内容框上**：`QGroupBox` 的 `margin-top` 只有 14px，标题行高 13px，
  基线刚好压着框线上边框，看着像写在框里。标题改占框外独立一行（`margin-top: 24px`
  配合 `left: 2px`、内边距收紧），两套主题都用
  `style().subControlRect(CC_GroupBox, …, SC_GroupBoxLabel/SC_GroupBoxFrame)`
  量过标题矩形不越过框矩形

### 测试
- 新增遮罩坐标/失败语义用例：裁剪框含右下像素（含横纵不等比与裁空取消）、
  行块与取色按轴换算、排版缓存按 `(scale, scale_y)` 作废、`[翻译失败 …]`
  不当译文、`paintEvent` 异常不外抛且留痕、磁吸不压扁选区、工具条精简可逆、
  剪贴板非阻塞重试真的把后续尝试排进事件循环
- **配置界面套件改成 pytest 用例**：原来的一串 `check(名称, 函数)` 共享同一个
  `config.ini`、同一个翻译缓存文件和同一份进程级主题，跑一半失败就污染后面，
  也没法单独重跑某一项。现在每条都是独立用例，配置/缓存/日志/OCR 路径全部
  重定向到该用例的临时目录，模态弹窗换成记录型替身（保存流程照跑但不阻塞），
  跑完把主题与 provider 注册表还原；7 个翻译 API 与 3 个 OCR 引擎的字段断言
  按参数化拆开，哪个引擎坏了报告里直接点名
- **要网络、要热键的用例显式开启**：真连各翻译接口与 API 矩阵的用例打上
  `online`、真拉起 `main.py` 的用例打上 `smoke`，分别要 `ST_RUN_ONLINE=1` /
  `ST_RUN_SMOKE=1` 才跑，默认 `pytest -q` 全离线且可重复——发版前置检查用的
  就是这条命令，不能因为断网或热键被占用而忽好忽坏
- **`QApplication` 由会话级 fixture 一直持有**：Qt 的 C++ 对象一旦随 Python
  引用被回收，之后再构造任何控件都会触发 `qFatal` 直接结束进程（没有 Python
  异常、没有回溯），用例必须共用同一个实例
- 新增 `tests/test_single_instance.py`：同一互斥体名第二次申请必须被拒、句柄
  关闭后可重新取得、重复 `acquire()` 幂等且不泄漏句柄、`ST_ALLOW_MULTI_INSTANCE=1`
  放行、提示文案提到托盘；非 Windows 平台整体跳过，用例各用唯一名字互不干扰
- 新增分组标题与快捷键状态行用例：前者按 `SC_GroupBoxLabel`/`SC_GroupBoxFrame`
  实量（标题底边不得越过框顶边，覆盖 ≥6 个分组），后者把注册状态的各种
  backend/错误组合参数化，断言文案、告警色与自动换行
- 新增安装包内置下载用例：钉住 `[Files]` 的 `download`+`ExternalSize`+`Hash`+
  `extractarchive` 与 `[Code]` 的跳过标记都在，同时断言脚本里不再出现任何
  `Exec(`、`.ps1` 引用，并检查发版流程确实是先出 OCR 包再编安装器

### 发版与安装
- **安装包的下载地址在编译期注入**：`make_release_package.py` 出完分卷顺手写
  `dist/release/ocr-artifact.iss`（第一卷附件名、字节数、整包 SHA256、卷数），
  `setup.iss` 编译期 include 它——Inno 的 `download` 标志强制要 `ExternalSize`，
  而 `iscc` 没有 SHA256/文件大小内置函数，装填端更算不出来。发版流程因此改成
  **先出 OCR 包、再编安装器**，反了就会拿上一版的校验值编出一个装不上的包；
  组件被切成多卷（内置下载只支持单附件）时发版当场中止，而不是产出一个勾了
  OCR 就必然报错的安装包
- **编译安装包需要 Inno Setup 7**：内置下载与 `extractarchive` 是 7 的能力，
  `publish_release.py` 的编译器候选去掉了 6.x；`Check` 回调在 7 里不接受
  `Param: String` 形参（报 Invalid prototype），改用无参函数
- **发版只认发布目标仓库**：动手前先核对 `origin` 就是本仓库，Release 的
  `target_commitish` 跟随当前分支；在 fork 里执行会当场中止，不会把版本和
  附件发到上游去
- **附件覆盖改为“传成功再删旧的”**：先删同名旧附件再上传，上传一失败该附件
  就没了，装填端只能报“附件不存在”；现在新附件落地后才删被它顶掉的旧份
- **令牌不进 URL**：查询串里的 `access_token` 会被代理和访问日志原样记下来，
  列附件、删附件改走 `Authorization: Bearer`（表单与分卷请求体里那份是接口
  要求的字段，保留）
- **查不到发行版不再一律当“不存在”**：只有 404 才走创建分支，401 与网络错误
  带着响应体照抛；否则令牌过期时报的是“创建 Release 失败”，看不出根因
- **出包失败不再报成功**：`dist/ocr-bundle` 缺失、语言包不齐、没有
  tesseract.exe 时，`collect_ocr_bundle.py` 与 `make_release_package.py`
  返回非 0，发版流程当场中止；切新分卷前清掉同名旧产物，上一次的 `.003`
  不会混进这次的包里
- **装填脚本区分 404 与网络故障**：只有 404 才算“分卷到此为止”，超时和 5xx
  直接失败退出，不把半套组件当完整的；SHA256 校验文件从可选变成必需
- **`setup_ocr.py` 的地址与标签**：`rstrip('.git')` 是按字符集剥后缀，改成
  精确去掉 `.git`；Gitee 没有 `latest/download` 地址（实测 404），必须显式给
  `--release v版本`；requests 抛的 HTTPError 不再冒出调用方，404 与网络故障
  分开返回，合并临时文件改唯一命名并在失败时也清掉
- **exe 带上版本资源**：`ST_VERSION` 传版本号时写进 Windows 文件属性——程序
  本体不显示版本，出问题时唯一能核对的就是右键属性；`PIL._tkinter_finder`
  从隐藏导入里去掉，它一进来就 `import tkinter`，而 tkinter 已被排除
- **安装时缺 `USERPROFILE` 会中止**：OCR 组件的落盘位置取当前用户配置文件目录
  （与运行时 `expanduser('~')` 同源），取不到时明确报错，而不是解到一个
  运行程序的用户找不到的地方

## [v1.3.0] — 2026-10-10 — 安装包瘦身：OCR 组件改为安装时从 Gitee 下载

### 变更
- **交付物只剩 `ScreenshotTranslator-Setup.exe`**：不再产出单文件 exe，
  onedir 仅作为安装器的输入目录（`release/onedir/`）
- **Tesseract 不再打进 exe**：225MB 的 OCR 运行最小集改为装填阶段从本仓库
  Gitee Release 附件下载（`ocr-components.zip.00N` + `.sha256`），解压到
  `%USERPROFILE%\.screenshot-translation\resources\`；安装包因此从 105MB 降到 30MB。
  新增 `scripts/fetch_ocr.ps1`（分卷合并、SHA256 校验、按 `ocr-version.txt`
  标记跳过重复下载、先解到临时目录再整体替换），
  安装脚本 `scripts/setup.iss` 在 `PrepareToInstall` 里调它
- **下载失败即中止安装**：`PrepareToInstall` 返回错误串让 Inno 在任何文件落盘前
  退出；勾选框「下载 OCR 组件」可取消，用于确实不需要本地识别的场景
- **卸载会清掉下载的识别组件**（`resources\tesseract`、`resources\tessdata` 与
  标记文件），用户数据目录里的配置与缓存保留
- **OCR 组件附件包名去掉日期**（固定 `ocr-components`）：装填器按名字取附件，
  带日期会让升级后的安装包找不到文件；分卷改由 `dist/ocr-bundle` 最小集产出
  （85MB，单个附件即可，不必再分卷）

### 修复
- **打包脚本漏了 OCR 出包步骤**：`scripts/publish_release.py` 现在一并产出
  OCR 附件分卷，并把版本号与 Release 标签一起注入 iss
  （`/DMyAppVersion` `/DMyAppOcrTag`），避免安装包引用的 tag 与实际上传附件的 tag 脱节
- **`setup.iss` 缺 UTF-8 BOM**：中文向导文案会被 Inno 按系统 ANSI（GBK）解释成乱码，
  现在文件带 BOM

### 测试
- 新增 `test_app_paths_ocr_component_location`：钉住「安装落盘位置」与
  「运行时探测首位候选」是同一个目录，防止两侧各改一半导致装完没有本地识别
- `scripts/fetch_ocr.ps1` 按本地 HTTP 源全量跑过：下载→校验→解压→识别出文字；
  同一标签重跑走跳过分支；标签不存在时退出码为 1
- pytest 48 passed

## [v1.2.0] — 2026-10-10 — 遮罩冻结、快捷键可靠性、默认配置不落盘与翻译提速

### 修复
- **截图时界面锁不住（选区里的内容还在刷新）**：遮罩是
  `WA_TranslucentBackground` 窗口，选区靠 `CompositionMode_Clear`“挖空”
  露出实时桌面，于是框选和看译文时自刷新的内容（视频、时钟、进度条）会继续
  动，框到的画面与最终识别到的画面还可能不是同一帧。现在按快捷键抓到的那一帧
  会铺在遮罩底层，选区从同一张冻结图重绘（选区外仍压暗角），结果态与加载态
  同样走冻结图：整个遮罩生命周期内屏幕是静止的一张快照
  （`managers/screenshot.py`，回归测试 `test_screenshot_overlay_freezes_screen`）。
  冻结图在遮罩关闭时释放（整屏位图是遮罩里最大的一块内存）
- **快捷键“时灵时不灵”：落到键盘钩子后就再也回不来了**：原生注册失败最常见的
  原因是组合被别的程序临时占着（本机实测默认的 `alt+z` 就是这种情况），而钩子
  会被系统在回调超时后静默摘掉、提权窗口/锁屏切换期间收不到按键。现在看门狗
  每次健康检查都顺手重试一次原生注册，占用一解除就自动切回系统投递，并摘掉
  钩子（避免同一次按键被两条路径各触发一次）；重试失败时保持钩子不动，不会让
  用户中途失去快捷键（`managers/hotkey.py`，回归测试
  `test_hotkey_backend_fallback_and_watchdog`）
- **兼容模式只写在日志里，用户看不见**：程序退到键盘钩子时启动后会用托盘通知
  明确告知“快捷键已降级为兼容模式”并建议换组合，不再等用户自己发现
  （`main.py::_notify_hotkey_conflict`）
- **防抖窗口会把刻意的第二次按键一起吃棹**：长按连发的防抖窗口 0.3s -> 0.15s
  （Windows 连发间隔约 30ms，0.15s 足够吞掉机器速率的连发，又不会把“关掉遮罩
  再按一次”的第二次按键吞掉；后者在用户看来就是快捷键没反应）
- **快捷键经常失效**：全局快捷键原来只有 keyboard 库的键盘钩子一条路，而钩子
  会被系统在回调超时（`LowLevelHooksTimeout`，默认 300ms）时**静默摘掉**，
  锁屏/远程桌面切换、提权窗口获得焦点后也收不到按键，用户侧看到的就是
  “快捷键时灵时不灵、只能重启程序”。现在改为**双层后端**：
  1. 首选 Windows 原生 `RegisterHotKey`（`managers/hotkey_native.py`）：系统解析
     按键后直接投递 `WM_HOTKEY`，没有钩子超时这一说，快捷键串写法与原来一致；
     本机实测默认的 `alt+z` 已被其他程序注册走（`ctrl+alt+z` 等组合可注册），
     过去这一冲突完全看不见，现在会退回钩子并在日志/设置窗口明确提示。
  2. 原生注册被占用时退回 keyboard 钩子，并配上**看门狗**（`managers/hotkey.py`）：
     每 15s 检查监听线程存活与注册是否还在，发现监听线程已退出就重建监听器、
     清掉“按下未抬起”的残留按键状态（残留会让快捷键组合永远匹配不上）并重新
     注册；此前这两种故障都只能靠重启程序恢复。
- **按键回调里的异常会让快捷键永久失联**：keyboard 库的处理线程没有异常保护，
  回调抛异常会让该线程直接退出，此后所有热键静默失效。回调现在只做线程切换，
  日志与截图调度全部搬到主线程执行（`_on_hotkey_pressed` → `_fire`），
  并加了 0.3s 防抖（钩子后端长按会连发，一次连发叠出好几张遮罩）
  （回归测试 `test_hotkey_callback_isolation`、`test_hotkey_parse`、
  `test_hotkey_backend_fallback_and_watchdog`）
- **残留/已销毁的遮罩引用会“吞掉”按键**：按下热键时只要 `_screenshot_widget`
  非空就当成“取消”，而引用可能只是残留（窗口已关闭或已被销毁），
  表现为热键按了没反应。现在先探测窗口是否真的还在显示：残留引用直接丢弃
  并正常开始本次截图（`managers/screenshot.py`，回归测试
  `test_screenshot_stale_widget`）

### 变更
- **遮罩覆盖整个虚拟桌面：多显示器一起冻结**：以前遮罩只盖主屏，副屏既不在
  冻结范围内（内容继续刷新），也框选不到副屏上的内容。现在按快捷键时抓拍整张
  虚拟桌面（`ImageGrab.grab(all_screens=True)`）、遮罩窗口铺满所有显示器，副屏
  也能直接框选；磁吸除桌面外沿外还认每块显示器的边界（跨屏接缝也是常用对齐线），
  操作提示条落在鼠标所在的那块屏上，钉图坐标按桌面原点换算（副屏在主屏左侧/
  上方时桌面原点为负）。各屏像素倍率不一致（混合 DPI 缩放）时退回主屏，
  避免单一缩放系数把坐标换算错（`managers/screenshot.py`，回归测试
  `test_screenshot_overlay_multi_screen`、`test_screenshot_snap_screen_seam`）。
  注：Pillow 的 `bbox` 是屏幕坐标，会被减掉虚拟桌面原点，整桌面抓拍必须不传
  `bbox`（多屏时传 `bbox=(0,0,宽,高)` 会裁到主屏内容再补黑边）
- **默认配置只在内存里用，不再凭空留下 `config.ini`**：以前首次启动会按默认值
  写一份 `config.ini` 出来，用户什么都没改也留下一个文件；现在默认值只在内存
  生效（每个选项本来就有 fallback），**改过设置才落盘**。文件存在但内容读坏时
  仍会就地修复，不会每次启动都回退默认值（`config.py`，回归测试
  `test_config_defaults_in_memory`）

### 性能
- **空选区的反馈快一倍**：本地引擎已判定“这张图没字”时，文本链路不再重跑一遍
  识别（Tesseract 单次约 0.6s，其中大头是模型加载），实测“框了个空区域”
  从 1.14s 降到 0.57s；云端引擎的空结果可能只是限流，仍走完整降级链
  （`managers/ocr.py`，回归测试 `test_ocr_empty_result_shortcut`）
- **逐块兜底翻译改为并发**：译文行数与块数对不齐时会逐块重译，原来串行发
  最多 8 个请求（实测 8 块 2.15s），现在并发 4 路、实测 8 块降到 0.82s、
  6 块 0.40s；单块失败只影响该块（`managers/screenshot.py`，回归测试
  `test_translate_blocks_parallel`）
- **启动预热翻译链路**：首个请求要付 DNS+TLS 握手（约 0.3s），启动后 0.8s
  用当前免费接口发一次短请求把连接池捂热，第一次截图直接省掉这一截；
  付费接口（LLM/百度/有道）不预热，不替用户花额度
  （`managers/translation.py::warm_up`，回归测试 `test_translation_warm_up`）

### 测试
- 修复 `tests/test_features.py` 里一个比失败更难查的坑：用例各自创建
  `QApplication` 且不持有引用，它被 GC 之后底层 C++ 对象随之销毁，
  再构造任何 `QWidget` 会触发 Qt 的 `qFatal`——进程**静默终止**（无异常、
  无回溯）。现统一由 `_ensure_qt_app()` 创建并长期持有引用。

## [v1.2.0] — 2026-10-10 — 主引擎重试策略、块坐标回映射与覆盖外扩修复

### 修复
- **主引擎没走自己的重试策略**：`_default_retry_handler()` 从未被覆盖，主引擎
  一直落在基类通用的 3 次/1s 策略上（退避 1s+2s，一次瞬时故障先白等约 3 秒
  才降级，还多打一次请求；云端翻译/OCR 是靠额度与计费的），而块级链路、
  降级链路用的却是 2 次/0.5s。现在 OCR 与翻译两个管理器都显式指定各自的重试器，
  主引擎退避从约 3.0s 降到约 0.5s、请求数 3 → 2（`managers/ocr.py`、
  `managers/translation.py`，回归测试 `test_primary_retry_policy` ×2）
- **就地覆盖的译文与原文错位**：块级识别的坐标只按 `image.width /
  processed.width` 缩回原图，漏算了预处理为了防截断而加的四周 12px 留白——
  留白图上满足 `x_pad = x_orig * factor + pad`，正确回映射要先减 pad 再除以
  factor。偏差为 `pad / factor`，随横向位置线性变化（左端右偏、右端左偏，
  中心恰好抵消）：2 倍放大时两端各偏约 6px，靠 2px 的覆盖外扩才没醒目地
  露馅。真实截屏实测（`scratch/probe_align.py` + `scratch/align_check.html`）：
  三行文本横向偏差从 +5/+2/-3px 降到 0/0/0px，原文字迹从“边缘露出”变为
  “完整覆盖”（`managers/ocr_providers/tesseract.py`，回归测试
  `test_block_coords_round_trip`）
- **大字号就地覆盖盖不住原文边缘**：覆盖块外扩一直是固定 2px，而字号越大
  笔画越粗、抗锯齿（含 ClearType 彩色边）外溢越宽——实测真实截屏上，
  固定 2px 对 21px 行高的可见字迹外露余量为 **0px**（再宽 1px 就露出原文），
  33px 行高也只剩 1px。改成横向按行高比例外扩（`行高 × 0.12`，夹在 2~6px）：
  常见 UI 行高仍是 2px（不改变原有观感），大字号行高 33px 的余量从 1px 提到
  3px。纵向不跟着变（行框本身已含升部/降部余量，实测字迹距框顶 2px、
  距框底 5~7px），免得向上去吃上一行的译文；译文起点仍锚在原文左边界，
  外扩变宽不会把译文推歪（`managers/result_render.py`，回归测试
  `test_cover_pad_adaptive`）
- **反复打开设置会重建窗口、丢掉未保存的输入**：托盘双击/菜单「设置」每次都
  新建一个 `ConfigWindow`，旧窗口被销毁——刚粘进去还没点保存的密钥/URL
  连同滚动位置一起消失，窗口位置也回到默认。现在已打开时只置前复用同一实例
  （`main.py`，回归测试 `test_config_ui` 第 12 项）

### 测试
- 新增**像素级就地覆盖回归** `test_inplace_cover_pixel_alignment`：离屏把四行
  真实文本渲染成真像素（真字体引擎，不弹窗不抓屏）→ 真 Tesseract 识别 →
  真 `paint_blocks` 绘制，然后逐像素确认原文的每一个可见像素（含抗锯齿彩边，
  阈值 250）都落在绘制出的覆盖块里，并核对块框与字迹偏差 ≤2px、大字号行的
  横向外扩确实按行高放宽。把原先只能手跑的 `scratch/probe_align.py` 变成了
  套件里自动跑的用例（引擎/中文训练数据缺失时跳过），已反向验证能抓住“坐标
  漏算留白”（报 dx=5）与“外扩退回固定 2px”两种回归。保留了 scratch 里的
  探针作为抓真屏 + 出视觉报告的对照工具

## [v1.2.0] — 2026-10-10 — 小图 OCR 识别修复与体验修复

### 修复
- **截图选区太小翻译不出来**：固定 2 倍放大对 20~30px 高的小选区远远不够——
  里面的中文只有约 12px，再叠加高斯模糊与固定 128 二值化，Tesseract 几乎
  必然识别为空。预处理改为：**小图自适应放大 2~4 倍（目标高约 64px）**、
  去掉高斯模糊与固定阈值（改为 autocontrast + Otsu 自适应二值化，深浅主题
  都能保住字迹）、二值化后四周留白防止字符贴边截断。实测真实屏幕 12~20px
  的 ClearType 中文，6 个用例从旧管线 2 个正确提升到 5 个全对
  （`managers/ocr_providers/tesseract.py`，回归测试 `test_preprocess_image` /
  `test_scale_factor` / `test_otsu_threshold`）
- **OCR 降级提示文本被送去翻译**：空白选区或引擎不可用时返回的
  “未识别到文字…”/“[OCR识别不可用…]”提示被当作原文调用翻译 API，
  白等一次网络请求后才把提示文本当译文展示；现在识别到提示文本直接
  跳过翻译阶段立即展示（`managers/screenshot.py`，回归测试
  `test_ocr_notice_not_translated`）
- **托盘双击防抖窗口过短**：防抖窗口上限 0.50s 恰好等于系统双击间隔默认值
  500ms，按系统速度双击时第二击事件几乎必然落在定时器触发之后，被误判为
  新一轮单击，造成“截图开了又关”。窗口改为系统间隔+50ms 余量（夹取到
  0.30~0.70s），并增加迟到第二击识别：武装后又有激活则改开设置
  （`managers/tray.py`，回归测试 `test_tray_debounce`）

### 清理
- 移除死代码与未用导入（`window_enum` 的占位赋值、`error_handler`/
  `pin_window`/`result_render`/`providers/llm` 的未用变量与导入），
  全库通过 pyflakes

## [v1.1.0] — 2026-09-27 — 界面主题（含浅色/白色主题）与代码审核修复

### 新增

#### 界面
- **浅色（白色）主题**：`managers/styles.py` 重构为调色板驱动的 QSS 生成器（`dark` / `light`），
  配置窗口新增“外观”分组下拉框；**切换立即预览，点“保存”后长期生效**，
  主题持久化在 `[UI] theme`（新增配置段，旧配置自动迁移补齐）
- **控件样式补齐**：滑条（轨道/已选段/圆角手柄）、滚动条、工具提示、下拉弹层、
  消息框在两套主题下都成套成对，浅色底上不再出现看不清的默认灰色控件
- **设置页滚动区**：“保存”按钮固定在滚动区下方，配置项变多后小屏设备也能完整操作

### 修复
- **钉图窗口按任意键报错**：`pin_window` 误用 `event.Copy`（`QKeyEvent` 上没有该属性）
  会在任何按键时抛 `AttributeError`；改为 `QKeySequence.Copy`，并补齐钉图的 Ctrl+C 复制
- **写 OCR 选项会重置遮罩参数**：`set_ocr_option` 在 `[OCR]` 段缺失时调用了整段默认值函数，
  把用户调好的 `snap_threshold`/`dim_opacity` 覆盖回 12/90；配置段默认值函数已解耦（回归测试固化）
- **扩展 provider 的配置存不下来**：配置窗口动态字段走硬编码 getter/setter 表，
  插件自己声明的字段读不到、写不进配置（与“插件无需改主程序”的承诺不符）；
  新增 `ConfigManager.get/set_translation_option` 通用通道，UI 回归用探针 provider 验证保存与回读
- **配置类错误被无意义重试**：未填密钥、引擎不支持能力、本地引擎识别不到文字，
  原本也要等两次指数退避（约 2–4 秒）才降级；新增 `NonRetryableError` 分类
  （`ProviderConfigError` / `ProviderUnsupportedError` / `ProviderEmptyResultError`），
  空白选区识别 **2.1s → 0.6s**，且提示从“OCR识别不可用，请检查配置”改为
  “未识别到文字，请重新框选包含文字的区域”
- **配置写盘改为原子替换**：先写同目录临时文件再 `os.replace`，写到一半被中断不再
  留下半截文件导致下次启动整份回退默认值（密钥、快捷键不会丢）
- **一次“保存”写盘 9 次 → 1 次**：新增 `ConfigManager.batch()` 批量上下文，
  配置窗口的十几个 setter 合为一次落盘
- **重译多打一次请求**：`_translate_blocks` 复用已算好的整段译文，
  跳过缓存重译时不再对同一段文本重复发请求
- **诊断信息全部丢失**：`hotkey.py`/`tray.py`/`config.py` 的 47 处 `print` 改为 `logger`——
  打包后没有控制台，print 全部看不到（热键注册失败曾经完全无痕，只能靠猜）
- 清理未使用导入与裸 `except`（钉图窗口、LLM provider、主应用退出路径）

### 变更
- 配置新增 `[UI] theme = dark|light`（默认 `dark`，不影响既有用户观感）

## [v1.0.0] — 2026-09-25 — 翻译/OCR 插件化与界面翻新

本次为一次集中迭代：**翻译/OCR 全面插件化、免费翻译默认直连、结果框交互增强、界面整体美化、遮罩重制与磁吸**。

### 新增

#### 翻译
- **翻译 API 插件架构**：`managers/providers/` 插件目录 + 注册表 + 启动自动发现；新增翻译服务只需放一个定义 `register(registry)` 的模块，配置界面自动出现新选项
- **Edge 免费翻译（新默认 `edge_free`）**：Microsoft Edge 内置翻译同款端点，无需密钥，国内可直连（实测 HTTP 200）
- **谷歌免费翻译 `google_free`**：Copyfish 同款免费端点，无需密钥（国内裸连不可达，有代理时可用）
- **大模型(LLM)翻译 `llm`**：任意 OpenAI 兼容接口（OpenAI/DeepSeek/通义/Kimi/本地 Ollama），自动剥离推理模型的 `<think>` 段落
- **目标语言可配置**：不再硬编码译中文，支持中/繁/英/日/韩/法/德/西/俄
- **降级链**：主API(重试3次) → 配置的降级API(轻量重试2次) → Edge免费 → 谷歌免费，逐级兜底不中断
- **单次翻译指定语言**：`perform_translation` 支持 `force_refresh`（跳过缓存）与 `target_lang`（本次翻译专用语言）参数，缓存键按语言隔离
- **长文本自动分块**，百度/有道按各自接口上限切分

#### OCR
- **OCR 引擎插件架构**：`managers/ocr_providers/` 与翻译同构，扩展方式一致
- **Tesseract provider（默认）**：原预处理逻辑（放大/灰度/二值化/对比度）迁入，识别语言可配置（本地离线，`tesseract_langs` 配置项）
- **百度云OCR provider（`baidu_cloud`）**：在线识别，中文效果更佳，access_token 自动缓存刷新
- **模拟OCR provider（`mock`）**：兜底降级，引擎不可用时返回提示文本
- **OCR 降级链**：当前引擎(重试) → 本地Tesseract → 模拟OCR

#### 界面与交互
- **程序图标**：Pillow 程序化绘制（`managers/icon.py`，蓝色渐变圆角 + 对话气泡 + "译"字），托盘/窗口/任务栏统一，附多尺寸 ico
- **深色蓝主题**：统一 QSS（`managers/styles.py`）应用于配置窗口与结果对话框；遮罩暗角/磁吸参数由配置驱动
- **托盘交互**：左键单击直接截图、双击打开设置（防抖窗口跟随系统双击速度，夹取 0.30–0.50s）、右键菜单；启动时托盘通知使用方式
- **结果对话框**：复制译文/复制原文（2秒"已复制"反馈）、重新翻译（跳过缓存走降级链，后台执行）、目标语言下拉框（切换即重译，不改全局配置）
- **截图遮罩重制**：柔和暗角（去窗口级压暗，选区100%原屏亮度）、蓝色发光选区+四角标记、尺寸气泡（贴边自动翻转）、操作提示条
- **磁吸对齐**：选区四边吸附附近窗口边缘与屏幕边（阈值12px），蓝色虚线指示吸附目标，裁剪所见即所得；窗口枚举基于 Win32（`managers/window_enum.py`）
- **遮罩参数可调**：配置窗口"截图遮罩"分组，磁吸阈值（`snap_threshold`，0–48px）与暗角透明度（`dim_opacity`，0–180）滑条

### 修复
- **Enter 确认截图崩溃隐患**：`QKeyEvent` 误传 `mouseReleaseEvent` 导致访问 `event.pos()` 崩溃；确认逻辑统一收口到 `_confirm_selection()`
- **选区被压暗**：移除 `setWindowOpacity(0.6)`，暗角改由绘制层控制，挖空选区恢复原屏亮度
- **尺寸气泡出屏**：贴屏幕顶部/边缘选择时气泡自动翻转与夹取
- **防抖退出保护**：托盘 `cleanup()` 取消待触发的单击，避免退出瞬间误发截图
- **结果对话框迟到结果**：重译完成前关闭对话框不再报 `RuntimeError`

### 重构
- **`managers/provider_common.py`**：翻译与 OCR 两套插件体系统一到单一来源——通用注册表、自动发现、`BaseProvider`、`ProviderChainManager`、MD5签名；两包 `__init__` 改为薄封装（约 -300 行重复代码）
- 配置读取统一容错：非法值回退默认、越界夹取

### 变更
- 默认翻译 API：`libretranslate` → `edge_free`（国内可直连）
- 默认快捷键：`Ctrl+Shift+A` → `Alt+Z`（配置项 `alt+z`，按下直接截图翻译）
- 配置窗口更名"设置"，启动默认最小化到托盘；**托盘提示通知只在首次运行弹一次**
  （文案精简为 `Alt+Z 开始截图翻译`），之后驻留托盘不再打扰，交互方式看图标悬停提示
- 旧配置文件自动迁移：自动补齐 `[OCR]`、`[Overlay]` 段
- **仓库只保留源码**：Tesseract 便携包+语言数据（约110MB）不入库；
  `scripts/make_release_package.py` 打为分卷 zip（≤90MB/卷）上传 Gitee Release 附件，
  克隆端 `scripts/setup_ocr.py` 自动下载、SHA256 校验、解压，支持 `--local` 离线恢复
- **分发包改为 onedir 目录形态**：`screenshot-translator.spec` + PyInstaller 打出
  `dist/ScreenshotTranslator/`（含图标、无控制台、内置Tesseract OCR与中英文语言包，
  开箱即用，整目录约297MB）；新增 `managers/app_paths.py` 统一双形态路径定位——
  打包态只读资源走 `_MEIPASS`（onedir 下即 `_internal`），可写文件见下条
- **可写数据迁到用户目录 `~/.screenshot-translation`**：打包态的 `config.ini`、
  `translation_cache.json` 与日志不再写在 exe 旁边，产物目录保持只读——
  装进 Program Files 或整目录覆盖升级都不会丢配置；`migrate_legacy_data()`
  把旧版留在 exe 同目录的配置与缓存首次启动搬进用户目录（只补缺、不覆盖、不删原件），
  源码运行仍写在项目根，不打扰开发者本地文件
- **OCR 瘦身打包**：`scripts/collect_ocr_bundle.py` 抽取运行必需的
  tesseract.exe+DLL+eng/chi_sim（排除约60MB训练工具），打包时自动收集最小集

### 性能与资源
- **启动 2.97s → 0.44s**：onedir 不再把 486MB 内容解压到 `%TEMP%\_MEI*` 后才运行，
  强制结束进程也不再遗留解包目录（此前每次异常退出留一份）
- **依赖去重裁剪**：tesseract 作为二进制数据收集时被依赖分析重复落到根目录，
  按真实 PE 导入表核实后仅保留 `libffi-8.dll`、`zlib1.dll`，删掉 47 个重复 DLL；
  同时剔除 Qt 的 QML/场景图/Vulkan/翻译包与 PIL 的 `_avif/_webp/_imagingtk` 等
  用不到的模块（binaries 212→157、datas 110→35）
- **OCR 引擎实例复用**：Tesseract provider 构造要探测引擎路径、跑一次
  `tesseract --version` 并扫盘定位 tessdata，改为按 provider 类缓存实例，
  配置重载时作废，一次翻译少起一个进程
- **结果态首帧 388ms → 100ms，重绘 2ms**：取色与排版（字体度量身踩）按
  「图像+块矩形+模式」缓存，换选区即作废；启动空闲期预热中文字体，
  避免第一次往画布画中文时现加载字体
- **截图大对象即时释放**：确认选区后 `crop().copy()` 并放下整屏原图（1440p 约 11MB），
  结果底图按需从 PIL 转换，不再常驻一份 1:1 QPixmap
- **日志轮转**：`screenshot_translation.log` 按 2MB × 3 份滚动，常驻托盘不再无限增长
- **测试与真实缓存隔离**：`test_features`/`test_config_ui` 走临时目录缓存文件，
  不再把结果写进项目根的 `translation_cache.json`
- 新增打包态数据目录用例（模拟 `sys.frozen`/`_MEIPASS` 与临时 HOME，验证可写路径、
  只补缺迁移、源码形态不变），`pytest tests -q` 21 passed

## [历史版本]

初始版本：截图 → Tesseract OCR → 翻译（LibreTranslate/必应/百度/有道）基础流程，含缓存、重试、进度显示、托盘与全局热键。
