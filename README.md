# 🎧 Audio Switcher — 音频设备自动切换工具

Windows 平台音频输出设备自动切换工具，支持按进程规则自动切换默认播放设备。

**用途示例**：打开游戏 → 自动切到耳机，关闭游戏 → 自动切回扬声器。

## 功能

- 🔍 **进程监控** — 后台扫描指定进程，检测启动/退出
- 🔄 **自动切换** — 进程启动/退出时自动切换 Windows 默认音频设备
- 🪟 **图形界面** — 可视化管理多条切换规则（`audio_switcher_gui.py`）
- 📝 **持久化配置** — 规则保存到 `config.json`，重启不丢失
- 📌 **系统托盘** — 关闭窗口时最小化到后台，持续监控

## 快速开始

### 1. 安装依赖

```bash
pip install psutil pycaw
```

### 2. 运行

**GUI 版（推荐）**：
```bash
python audio_switcher_gui.py
```

**CLI 版**：
```bash
python audio_switcher.py
```

**一键启动**：双击 `启动音频切换.bat`（自动安装依赖、提权、启动 GUI）

> ⚠️ 切换默认音频设备需要**管理员权限**，`.bat` 脚本会自动请求提权。

## 文件结构

```
自动音频/
├── audio_switcher.py       # CLI 版，针对三角洲行动硬编码
├── audio_switcher_gui.py   # GUI 版，通用规则引擎
├── 启动音频切换.bat         # 一键启动脚本（自动提权+装依赖）
├── config.json             # 规则配置（运行时自动生成，已 gitignore）
└── README.md
```

## 规则说明

每条规则包含：

| 字段 | 说明 |
|------|------|
| 规则名称 | 方便识别（如"三角洲"） |
| 进程名 | 监控的 `.exe` 文件名关键词 |
| 目标设备 | 进程启动时切换到的音频设备关键词 |
| 返回设备 | 进程退出时切回的设备（留空=不切回） |

在 GUI 中点击「添加规则」即可配置，设备列表会自动从系统读取。

## 技术栈

- **Python 3**
- **psutil** — 进程扫描
- **pycaw** — Windows Core Audio API 封装
- **tkinter** — GUI

## License

MIT
