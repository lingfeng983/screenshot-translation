# 依赖升级策略

本文档规定 `requirements.txt` / `requirements-dev.txt` / `constraints.txt` 三份清单
怎么改、什么时候改、改完必须验证什么。目标是：**任何一次依赖升级都能在半天内
被判定为"可以发"或"必须回滚"，而不是靠感觉。**

## 1. 三份清单的分工

| 文件 | 作用 | 谁来改 |
| --- | --- | --- |
| `requirements.txt` | 运行时依赖的**兼容范围**（下界 + 上界） | 评估后确认某版本可用时放宽/收紧 |
| `requirements-dev.txt` | 开发与发版工具（pytest / ruff / mypy / PyInstaller） | 同上 |
| `constraints.txt` | 一组**精确版本**，用于逐字节复现（发版、CI 缓存、回归对比） | 每次升级依赖时同步更新 |

安装口径：

```bash
# 日常开发：按范围装
python -m pip install -r requirements.txt -r requirements-dev.txt

# 发版 / 排查 / 回归对比：钉死版本
python -m pip install -r requirements.txt -r requirements-dev.txt -c constraints.txt
```

`constraints.txt` 不会主动安装包，只会把被选中的包钉在指定版本上。

## 2. 依赖分层与各自的升级口径

| 依赖 | 当前口径 | 为什么 | 升级策略 |
| --- | --- | --- | --- |
| `rapidocr==3.10.0`、`onnxruntime==1.31.1` | **钉死** | 模型文件与推理 ABI 随版本变化；换版本等于换识别效果，且要重新验证 PyInstaller 打包裁剪 | 单开分支升级，必须重跑 OCR 精度与打包冒烟 |
| `PyQt5>=5.15.10,<5.16` | 窄范围 | 跨大版本有行为变化（渲染、事件、高 DPI） | 只接受 5.15.x 补丁；5.16 需独立评估 |
| `Pillow>=10,<13`、`numpy>=1.26,<3`、`opencv-python-headless>=4.9,<6` | 范围 | 图像处理链路长，跨大版本易出现"本机好、用户机器崩" | 上界放宽前必须跑全量测试 + UI 视觉回归 + 一次真实截图链路 |
| `keyboard==0.13.5` | **钉死** | 0.13.5 之后上游长期未发新版，松绑没有收益 | 保持不动，除非上游复活 |
| `pystray>=0.19,<0.20` | 窄范围 | 托盘行为与图标渲染随版本变动 | 只接受 0.19.x |
| `requests>=2.31,<3` | 范围 | 稳定，破坏性变化集中在 3.x | 大版本单独评估 |
| `pytest` / `ruff` / `mypy` / `PyInstaller` | 范围（dev） | 只影响开发与发版 | PyInstaller 升级必须重新验证安装包能启动 |

## 3. 硬约束：导入顺序

**同一进程内必须先导入 `onnxruntime` 再导入 PyQt5**，否则进程在 onnxruntime 模块
初始化阶段直接段错误（0xC0000005，无 Python 异常、无日志）。

已经兜住这件事的位置，升级时不要破坏：

- `tests/conftest.py`：会话开始前先 `import onnxruntime`
- `scripts/rt_preload_onnx.py` + `scripts/pyi_preload/`：PyInstaller 运行时钩子
- `managers/ocr_providers/rapidocr.py`：延迟导入并遵守既有顺序

新增任何"在 Qt 之前加载原生扩展"的依赖时，必须同步这条约束。

## 4. 升级流程（每次都照做）

1. **开分支**：`chore/deps-<包名>-<版本>`，不要在功能分支上顺手升。
2. **改清单**：同时改 `requirements.txt`（范围）与 `constraints.txt`（精确版本）。
3. **干净环境安装**：新建 venv，只按 `constraints.txt` 装，确认没有依赖被悄悄降级。
4. **全量测试**：`python -m pytest tests/ -q`，必须全绿（当前基线 327 passed / 4 skipped）。
5. **UI 视觉回归**：`python -m pytest tests/test_ui_visual_regression.py -q`；
   需要人工看图时加 `ST_VISUAL_SHOTS=1`，PNG 输出到 `scratch/shots/`。
6. **打包冒烟**：`python -m PyInstaller screenshot-translator.spec` 后实际启动一次安装包，
   确认托盘、快捷键、OCR、翻译四条主链路都能走通。
7. **性能基线对比**：跑一轮真实截图翻译，用设置页「使用统计」或
   `managers.telemetry.summarize()` 看识别/翻译耗时的 P50 / P90；
   相比上一版劣化超过 15% 就要说明原因，否则回滚。
8. **写 CHANGELOG**：写清"升了什么、为什么升、有什么可观察变化"。

## 5. 什么时候允许升

| 场景 | 允许的动作 |
| --- | --- |
| 安全漏洞（CVE） | 立即评估；无法绕过时走加急流程（只做 4/6/8 三步） |
| 补丁版本（x.y.Z） | 随时，可与功能改动同批 |
| 次版本（x.Y.0） | 按月评估一次，攒批升级，避免每次发版都动依赖 |
| 大版本（X.0.0） | 单独分支 + 单独发版，不与功能改动混在一起 |

## 6. 回滚

- 依赖回滚以 `constraints.txt` 为准：把它恢复到上一个提交，重新建 venv 即可。
- 每次发版给 `constraints.txt` 打 tag（`deps-YYYYMMDD`），回滚时直接取对应 tag。
- 出现"只在打包后崩"时，先用源码态复现（`ST_ALLOW_MULTI_INSTANCE=1`），
  再决定是回滚依赖还是修运行时钩子。

## 7. 常见坑位清单

- `opencv-python-headless` 换成带 GUI 的 `opencv-python`：会引入 Qt 冲突，**不要换**。
- 安装包裁剪掉了 WebP 编码插件：选 WebP 保存会自动回落 PNG，升级 Pillow 后要重新确认。
- `pystray` 升级后托盘图标可能变空白：必须真机看一眼托盘。
- `PyInstaller` 升级后 `--hidden-import` 需求可能变化：冒烟必须包含冷启动。
