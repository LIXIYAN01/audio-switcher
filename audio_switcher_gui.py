#!/usr/bin/env python3
"""
音频设备自动切换 GUI — 按应用配置音频输出设备
=============================================

功能：
  - 可视化管理「打开某应用 → 切换到指定音频设备」的规则
  - 支持多规则同时监控
  - 可配置应用关闭时是否切回默认设备
  - 配置自动保存到 config.json
  - 最小化到任务栏，后台静默运行

依赖：pip install psutil pycaw
运行：python audio_switcher_gui.py
"""

import json
import os
import sys
import time
import threading
import ctypes
import traceback
from dataclasses import dataclass, field, asdict
from pathlib import Path

# ── 依赖检查 ─────────────────────────────────────────────────
_deps_ok = True
_missing = []

try:
    import psutil
except ImportError:
    _missing.append("psutil")
    _deps_ok = False

try:
    from pycaw.pycaw import AudioUtilities, AudioDeviceState, ERole
except ImportError:
    _missing.append("pycaw")
    _deps_ok = False

# ── tkinter 导入 ─────────────────────────────────────────────
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

CONFIG_PATH = Path(__file__).parent / "config.json"


# ============================================================
#  🎯 音频设备管理器（重用原脚本逻辑）
# ============================================================
class AudioManager:
    """Windows 音频输出设备管理（基于 pycaw）"""

    @staticmethod
    def _ensure_com_init():
        Ole32 = ctypes.WinDLL("ole32")
        Ole32.CoInitializeEx(None, 0)

    @staticmethod
    def list_output_devices():
        """
        返回所有输出设备列表。
        返回: [(friendly_name, device_id, state_str, is_active), ...]
        """
        if not _deps_ok:
            return []
        AudioManager._ensure_com_init()
        all_devs = AudioUtilities.GetAllDevices()
        result = []
        for dev in all_devs:
            try:
                name = dev.FriendlyName
                dev_id = dev.id
                state = dev.state
            except Exception:
                continue

            lname = name.lower()
            skip_kw = ["麦克风", "microphone", "aux", "线路输入"]
            if any(kw in lname for kw in skip_kw):
                continue

            state_str = str(state).split(".")[-1]
            is_active = (state == AudioDeviceState.Active)
            result.append((name, dev_id, state_str, is_active))
        return result

    @staticmethod
    def switch_by_keyword(keyword: str, role: int = 0):
        """
        按关键词切换默认设备。
        返回: (成功 bool, 设备名称 str, 错误信息 str)
        """
        if not _deps_ok:
            return False, "", "缺少依赖"
        AudioManager._ensure_com_init()
        devs = AudioManager.list_output_devices()
        keyword_lower = keyword.lower()

        # 第一轮：精确子串匹配 + Active 状态
        fallback = None
        for name, dev_id, state_str, is_active in devs:
            if keyword_lower in name.lower():
                if is_active:
                    if AudioManager._set_default(dev_id, role):
                        return True, name, ""
                    else:
                        return False, name, "SetDefaultDevice 调用失败"
                else:
                    fallback = (name, dev_id)

        # 第二轮：用兜底设备
        if fallback:
            name, dev_id = fallback
            if AudioManager._set_default(dev_id, role):
                return True, f"{name} (非活跃)", ""
            return False, name, "SetDefaultDevice 调用失败"

        # 第三轮：模糊匹配
        for name, dev_id, state_str, is_active in devs:
            words = keyword_lower.split()
            if all(w in name.lower() for w in words):
                if is_active:
                    if AudioManager._set_default(dev_id, role):
                        return True, name, ""
                    return False, name, "SetDefaultDevice 调用失败"

        return False, "", f"未找到匹配 '{keyword}' 的设备"

    @staticmethod
    def _set_default(device_id: str, role: int = 0):
        role_map = {0: ERole.eConsole, 1: ERole.eMultimedia, 2: ERole.eCommunications}
        er = role_map.get(role, ERole.eConsole)
        try:
            AudioUtilities.SetDefaultDevice(device_id, [er])
            return True
        except Exception:
            return False


# ============================================================
#  📋 规则数据结构
# ============================================================
@dataclass
class Rule:
    name: str           # 显示名称（如 "三角洲游戏"）
    process: str        # 进程名关键词（如 "DeltaForceClient-Win64-Shipping"）
    target_device: str  # 应用启动时切换到的设备关键词
    return_device: str  # 应用关闭时切回的设备关键词（空=不切回）

    def to_dict(self):
        return asdict(self)

    @staticmethod
    def from_dict(d):
        return Rule(
            name=d.get("name", ""),
            process=d.get("process", ""),
            target_device=d.get("target_device", ""),
            return_device=d.get("return_device", ""),
        )


# ============================================================
#  💾 配置管理
# ============================================================
class Config:
    def __init__(self, path=CONFIG_PATH):
        self.path = Path(path)
        self.rules: list[Rule] = []

    def load(self):
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self.rules = [Rule.from_dict(r) for r in data.get("rules", [])]
            except Exception:
                self.rules = []
        else:
            # 从原脚本迁移默认规则
            self.rules = [
                Rule(
                    name="三角洲",
                    process="DeltaForceClient-Win64-Shipping",
                    target_device="USB Audio Device",
                    return_device="Mi Monitor",
                )
            ]

    def save(self):
        data = {"rules": [r.to_dict() for r in self.rules]}
        self.path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


# ============================================================
#  🔍 进程监控引擎
# ============================================================
class AppMonitor:
    """后台监控多个进程，按规则切换音频设备"""

    def __init__(self, rules: list[Rule], log_callback=None, status_callback=None):
        self.rules = rules
        self.log_callback = log_callback or (lambda msg: None)
        self.status_callback = status_callback or (lambda rule_name, status: None)
        self.running = False
        self._thread = None
        # 记录每个规则的进程当前是否活跃
        self._active: dict[str, bool] = {r.name: False for r in rules}
        self._process_map: dict[str, str] = {}  # process_name → rule name

    def _match_process(self, proc_name: str, keyword: str) -> bool:
        """检查进程名是否匹配关键词（不区分大小写）"""
        pn = proc_name.lower()
        kw = keyword.lower()
        return kw in pn or pn in kw

    def _scan_loop(self):
        self.log_callback(f"[监控] 已启动，监控 {len(self.rules)} 条规则")
        while self.running:
            time.sleep(2)
            try:
                running_procs = set()
                for proc in psutil.process_iter(["name"]):
                    try:
                        running_procs.add(proc.info["name"])
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        continue
            except Exception as e:
                self.log_callback(f"[监控] 扫描出错：{e}")
                continue

            for rule in self.rules:
                found = any(
                    self._match_process(p, rule.process)
                    for p in running_procs
                )
                was_active = self._active.get(rule.name, False)

                if found and not was_active:
                    # 进程出现 → 切换设备
                    self._active[rule.name] = True
                    self.status_callback(rule.name, "running")
                    self.log_callback(f"[规则] {rule.name} 应用已启动 → 切换 '{rule.target_device}'")
                    ok, dev_name, err = AudioManager.switch_by_keyword(rule.target_device)
                    if ok:
                        self.log_callback(f"[切换] 已切换至: {dev_name}")
                    else:
                        self.log_callback(f"[失败] {err}")

                elif not found and was_active:
                    # 进程退出 → 切回设备（如果配置了）
                    self._active[rule.name] = False
                    self.status_callback(rule.name, "idle")
                    self.log_callback(f"[规则] {rule.name} 应用已退出")
                    if rule.return_device:
                        self.log_callback(f"[规则] 切回 '{rule.return_device}'")
                        ok, dev_name, err = AudioManager.switch_by_keyword(rule.return_device)
                        if ok:
                            self.log_callback(f"[切换] 已切回: {dev_name}")
                        else:
                            self.log_callback(f"[失败] {err}")

        self.log_callback("[监控] 已停止")

    def start(self):
        if self.running:
            return
        self.running = True
        self._active = {r.name: False for r in self.rules}
        self._thread = threading.Thread(target=self._scan_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self.running = False
        if self._thread:
            self._thread.join(timeout=3)
        for r in self.rules:
            self.status_callback(r.name, "idle")


# ============================================================
#  🪟 规则编辑对话框
# ============================================================
class RuleDialog(tk.Toplevel):
    def __init__(self, parent, rule: Rule = None, title="添加规则"):
        super().__init__(parent)
        self.title(title)
        self.result = None  # Rule or None
        self._editing = rule

        # 窗口设置
        self.geometry("520x380")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        # 居中
        self.update_idletasks()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        px, py = parent.winfo_x(), parent.winfo_y()
        self.geometry(f"+{px + (pw - 520) // 2}+{py + (ph - 380) // 2}")

        self._build_ui(rule)

    def _build_ui(self, rule: Rule = None):
        pad = {"padx": 12, "pady": 6}

        # ── 应用名称 ──
        ttk.Label(self, text="规则名称（方便识别）:").pack(anchor="w", **pad)
        self.name_var = tk.StringVar(value=rule.name if rule else "")
        self.name_entry = ttk.Entry(self, textvariable=self.name_var, width=60)
        self.name_entry.pack(fill="x", **pad)
        self.name_entry.focus_set()

        # ── 进程名 ──
        ttk.Label(self, text="进程名（监控的 .exe 文件名）:").pack(anchor="w", **pad)
        proc_frame = ttk.Frame(self)
        proc_frame.pack(fill="x", **pad)
        self.proc_var = tk.StringVar(value=rule.process if rule else "")
        self.proc_entry = ttk.Entry(proc_frame, textvariable=self.proc_var, width=45)
        self.proc_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(proc_frame, text="浏览...", command=self._browse_exe).pack(side="left", padx=(6, 0))

        # ── 目标设备 ──
        ttk.Label(self, text="应用启动时切换到:").pack(anchor="w", **pad)
        self.target_var = tk.StringVar(value=rule.target_device if rule else "")
        self.target_combo = ttk.Combobox(self, textvariable=self.target_var, width=57)
        self.target_combo.pack(fill="x", **pad)
        self._populate_device_combo(self.target_combo, rule.target_device if rule else None)

        # ── 返回设备 ──
        ttk.Label(self, text="应用关闭时切回（留空=不切回）:").pack(anchor="w", **pad)
        self.return_var = tk.StringVar(value=rule.return_device if rule else "")
        self.return_combo = ttk.Combobox(self, textvariable=self.return_var, width=57)
        self.return_combo.pack(fill="x", **pad)
        self._populate_device_combo(self.return_combo, rule.return_device if rule else None)

        # ── 刷新设备列表 ──
        refresh_frame = ttk.Frame(self)
        refresh_frame.pack(fill="x", **pad)
        ttk.Button(refresh_frame, text="🔄 刷新设备列表",
                   command=self._refresh_devices).pack(side="left")

        # ── 按钮 ──
        btn_frame = ttk.Frame(self)
        btn_frame.pack(fill="x", pady=(8, 12), padx=12)
        ttk.Button(btn_frame, text="保存", command=self._on_save).pack(side="right", padx=(6, 0))
        ttk.Button(btn_frame, text="取消", command=self.destroy).pack(side="right")

    def _populate_device_combo(self, combo, current_value=None):
        devices = AudioManager.list_output_devices()
        values = ["（自定义...）"] + [f"✅ {n}" if a else f"  {n}" for n, _, _, a in devices]
        combo["values"] = values
        if current_value and current_value in [n for n, _, _, _ in devices]:
            idx = [n for n, _, _, _ in devices].index(current_value) + 1
            combo.current(idx)
        elif current_value:
            combo.set(current_value)
        else:
            combo.current(0)

    def _refresh_devices(self):
        self._populate_device_combo(self.target_combo, self.target_var.get())
        self._populate_device_combo(self.return_combo, self.return_var.get())

    def _clean_device_name(self, raw: str) -> str:
        """去掉组合框中的状态标记"""
        raw = raw.strip()
        if raw.startswith("✅ "):
            return raw[2:]
        if raw == "（自定义...）":
            return ""
        return raw

    def _browse_exe(self):
        path = filedialog.askopenfilename(
            title="选择应用程序 (.exe)",
            filetypes=[("可执行文件", "*.exe"), ("所有文件", "*.*")],
        )
        if path:
            exe_name = Path(path).stem  # 去掉 .exe
            self.proc_var.set(exe_name)

    def _on_save(self):
        name = self.name_var.get().strip()
        process = self.proc_var.get().strip()
        target = self._clean_device_name(self.target_var.get())
        return_dev = self._clean_device_name(self.return_var.get())

        if not name:
            messagebox.showwarning("提示", "请输入规则名称")
            return
        if not process:
            messagebox.showwarning("提示", "请输入进程名")
            return
        if not target:
            messagebox.showwarning("提示", "请选择或输入目标音频设备")
            return

        self.result = Rule(
            name=name,
            process=process,
            target_device=target,
            return_device=return_dev,
        )
        self.destroy()


# ============================================================
#  🏠 主窗口
# ============================================================
class MainWindow:
    def __init__(self, root: tk.Tk, config: Config):
        self.root = root
        self.config = config
        self.monitor: AppMonitor = None
        self.monitoring = False

        self._build_ui()
        self._refresh_rules_list()

        # 窗口关闭 → 最小化到后台（不退出）
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ── UI 构建 ───────────────────────────────────────────────
    def _build_ui(self):
        self.root.title("🎧 音频设备自动切换")
        self.root.geometry("740x520")
        self.root.minsize(680, 400)

        # 样式
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TButton", padding=6, font=("微软雅黑", 9))
        style.configure("TLabel", font=("微软雅黑", 9))
        style.configure("Treeview", font=("微软雅黑", 9), rowheight=26)
        style.configure("Treeview.Heading", font=("微软雅黑", 9, "bold"))

        # ── 顶部标题栏 ──
        header = ttk.Frame(self.root)
        header.pack(fill="x", padx=12, pady=(10, 0))

        ttk.Label(
            header, text="🎧 音频设备自动切换",
            font=("微软雅黑", 14, "bold"),
        ).pack(side="left")

        # 监控状态指示灯
        self.status_frame = ttk.Frame(header)
        self.status_frame.pack(side="right")
        self.status_dot = tk.Canvas(self.status_frame, width=16, height=16, highlightthickness=0)
        self.status_dot.pack(side="left", padx=(0, 6))
        self._draw_dot("gray")
        self.status_text = ttk.Label(self.status_frame, text="未监控", font=("微软雅黑", 9))
        self.status_text.pack(side="left")

        # ── 规则表格 ──
        table_frame = ttk.Frame(self.root)
        table_frame.pack(fill="both", expand=True, padx=12, pady=(8, 4))

        columns = ("status", "name", "process", "target", "return")
        self.tree = ttk.Treeview(table_frame, columns=columns, show="headings", selectmode="browse")

        self.tree.heading("status", text="状态")
        self.tree.heading("name", text="规则名称")
        self.tree.heading("process", text="监控进程")
        self.tree.heading("target", text="启动→切换设备")
        self.tree.heading("return", text="关闭→切回设备")

        self.tree.column("status", width=50, anchor="center")
        self.tree.column("name", width=120)
        self.tree.column("process", width=180)
        self.tree.column("target", width=160)
        self.tree.column("return", width=160)

        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self.tree.bind("<Double-1>", lambda e: self._edit_rule())

        # ── 按钮栏 ──
        btn_bar = ttk.Frame(self.root)
        btn_bar.pack(fill="x", padx=12, pady=(4, 4))

        ttk.Button(btn_bar, text="➕ 添加规则", command=self._add_rule).pack(side="left", padx=(0, 4))
        ttk.Button(btn_bar, text="✏️ 编辑规则", command=self._edit_rule).pack(side="left", padx=(0, 4))
        ttk.Button(btn_bar, text="🗑 删除规则", command=self._delete_rule).pack(side="left", padx=(0, 16))
        ttk.Separator(btn_bar, orient="vertical").pack(side="left", fill="y", padx=8)
        self.start_btn = ttk.Button(btn_bar, text="▶ 开始监控", command=self._toggle_monitor)
        self.start_btn.pack(side="left", padx=(8, 4))
        ttk.Button(btn_bar, text="📋 查看设备", command=self._show_devices).pack(side="left", padx=(4, 0))

        # ── 日志区 ──
        log_frame = ttk.LabelFrame(self.root, text="运行日志", padding=4)
        log_frame.pack(fill="both", expand=False, padx=12, pady=(0, 8))

        self.log_text = tk.Text(
            log_frame, height=6, font=("Consolas", 9),
            wrap="word", state="disabled", bg="#1e1e1e", fg="#d4d4d4",
            insertbackground="white",
        )
        self.log_text.pack(fill="both", expand=True)

        # 日志滚动条
        log_scroll = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        log_scroll.pack(side="right", fill="y")
        self.log_text.configure(yscrollcommand=log_scroll.set)

        # ── 权限提示 ──
        self._check_admin()

    # ── 状态指示 ───────────────────────────────────────────────
    def _draw_dot(self, color):
        self.status_dot.delete("all")
        self.status_dot.create_oval(2, 2, 14, 14, fill=color, outline="")

    def _set_monitoring_status(self, active: bool):
        if active:
            self._draw_dot("#4caf50")
            self.status_text.config(text="监控中", foreground="#4caf50")
            self.start_btn.config(text="⏸ 停止监控")
        else:
            self._draw_dot("#9e9e9e")
            self.status_text.config(text="未监控", foreground="#9e9e9e")
            self.start_btn.config(text="▶ 开始监控")

    # ── 规则列表 ───────────────────────────────────────────────
    def _refresh_rules_list(self):
        for item in self.tree.get_children():
            self.tree.delete(item)
        for r in self.config.rules:
            status = "●" if (self.monitor and self.monitor._active.get(r.name)) else "○"
            self.tree.insert("", "end", values=(
                status,
                r.name,
                r.process,
                r.target_device,
                r.return_device or "（不切换）",
            ))

    def _get_selected_rule(self) -> tuple[int, Rule]:
        sel = self.tree.selection()
        if not sel:
            return -1, None
        idx = self.tree.index(sel[0])
        return idx, self.config.rules[idx]

    # ── 日志 ───────────────────────────────────────────────────
    def log(self, msg: str):
        self.root.after(0, self._log_impl, msg)

    def _log_impl(self, msg: str):
        self.log_text.config(state="normal")
        timestamp = time.strftime("%H:%M:%S")
        self.log_text.insert("end", f"[{timestamp}] {msg}\n")
        self.log_text.see("end")
        self.log_text.config(state="disabled")

    # ── 按钮事件 ───────────────────────────────────────────────
    def _add_rule(self):
        dialog = RuleDialog(self.root, title="添加规则")
        self.root.wait_window(dialog)
        if dialog.result:
            self.config.rules.append(dialog.result)
            self.config.save()
            self._refresh_rules_list()
            self.log(f"已添加规则: {dialog.result.name}")

    def _edit_rule(self):
        idx, rule = self._get_selected_rule()
        if rule is None:
            messagebox.showinfo("提示", "请先选中一条规则")
            return
        dialog = RuleDialog(self.root, rule=rule, title="编辑规则")
        self.root.wait_window(dialog)
        if dialog.result:
            self.config.rules[idx] = dialog.result
            self.config.save()
            self._refresh_rules_list()
            self.log(f"已更新规则: {dialog.result.name}")

    def _delete_rule(self):
        idx, rule = self._get_selected_rule()
        if rule is None:
            messagebox.showinfo("提示", "请先选中一条规则")
            return
        if messagebox.askyesno("确认删除", f"确定要删除规则「{rule.name}」吗？"):
            del self.config.rules[idx]
            self.config.save()
            self._refresh_rules_list()
            self.log(f"已删除规则: {rule.name}")

    def _toggle_monitor(self):
        if self.monitoring:
            self._stop_monitor()
        else:
            self._start_monitor()

    def _start_monitor(self):
        if not self.config.rules:
            messagebox.showwarning("提示", "请先添加至少一条规则")
            return
        if not _deps_ok:
            messagebox.showerror("依赖缺失", f"请先安装依赖：pip install {' '.join(_missing)}")
            return

        self.monitor = AppMonitor(
            rules=self.config.rules,
            log_callback=self.log,
            status_callback=self._on_rule_status_change,
        )
        self.monitor.start()
        self.monitoring = True
        self._set_monitoring_status(True)
        self.log(f"▶ 监控已启动，共 {len(self.config.rules)} 条规则")

    def _stop_monitor(self):
        if self.monitor:
            self.monitor.stop()
            self.monitor = None
        self.monitoring = False
        self._set_monitoring_status(False)
        self._refresh_rules_list()
        self.log("⏸ 监控已停止")

    def _on_rule_status_change(self, rule_name: str, status: str):
        """从监控线程回调 → 更新 UI（线程安全）"""
        self.root.after(0, self._update_rule_status_ui, rule_name, status)

    def _update_rule_status_ui(self, rule_name: str, status: str):
        for item in self.tree.get_children():
            vals = self.tree.item(item, "values")
            if vals[1] == rule_name:
                new_vals = list(vals)
                new_vals[0] = "●" if status == "running" else "○"
                self.tree.item(item, values=tuple(new_vals))
                break

    def _show_devices(self):
        if not _deps_ok:
            messagebox.showerror("依赖缺失", f"请先安装：pip install {' '.join(_missing)}")
            return
        devices = AudioManager.list_output_devices()
        lines = ["当前音频输出设备：", "─" * 50]
        for name, _, state_str, is_active in devices:
            marker = "✅" if is_active else "  "
            lines.append(f"  {marker} {name}  ({state_str})")
        lines.append("─" * 50)
        messagebox.showinfo("音频设备列表", "\n".join(lines))

    def _on_close(self):
        """关闭窗口 → 如果正在监控则最小化到后台"""
        if self.monitoring:
            self.root.withdraw()
            self.log("窗口已隐藏，后台继续监控。右键任务栏图标可恢复。")
        else:
            self._quit()

    def _quit(self):
        if self.monitoring:
            self._stop_monitor()
        self.root.destroy()

    def _check_admin(self):
        try:
            is_admin = ctypes.windll.shell32.IsUserAnAdmin()
        except Exception:
            is_admin = False
        if not is_admin:
            self.log("⚠ 提示：非管理员权限，切换音频设备可能失败。请以管理员身份运行。")
            self.root.after(1500, lambda: messagebox.showinfo(
                "权限提示",
                "切换默认音频设备需要管理员权限。\n\n"
                "建议：右键 python.exe → 以管理员身份运行，\n"
                "或在 bat 脚本中设置管理员启动。"
            ))


# ============================================================
#  🚀 程序入口
# ============================================================
def main():
    if not _deps_ok:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(
            "依赖缺失",
            f"缺少以下 Python 包：\n  {' '.join(_missing)}\n\n"
            f"请在命令行运行：\n  pip install {' '.join(_missing)}",
        )
        sys.exit(1)

    config = Config()
    config.load()

    root = tk.Tk()
    app = MainWindow(root, config)

    # 窗口居中
    root.update_idletasks()
    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    w = root.winfo_width()
    h = root.winfo_height()
    root.geometry(f"+{(sw - w) // 2}+{(sh - h) // 2}")

    root.mainloop()


if __name__ == "__main__":
    main()
