"""
三角洲（Delta Force）音频输出设备自动切换脚本 v2
================================================

功能：
  - 后台监控 "三角洲" 游戏进程是否运行
  - 游戏启动时 → 自动切换到耳机（Headphones）
  - 游戏关闭时 → 自动切换到扬声器（Speakers）

依赖：pip install psutil pycaw
运行：python audio_switcher.py

注意：
  首次使用需要以"管理员权限"运行本脚本，
  因为切换默认音频设备需要管理员权限。
"""

import time
import sys
import os
import threading
import signal
from enum import Enum

# ── 依赖检查 ─────────────────────────────────────────────────
_deps_ok = True
try:
    import psutil
except ImportError:
    print("[错误] 缺少 psutil，请运行：pip install psutil")
    _deps_ok = False

try:
    from pycaw.pycaw import AudioUtilities, AudioDeviceState, ERole
    from comtypes import CLSCTX_ALL
except ImportError:
    print("[错误] 缺少 pycaw，请运行：pip install pycaw")
    _deps_ok = False

if not _deps_ok:
    input("\n按回车退出...")
    sys.exit(1)


# ── 音频设备管理器 ───────────────────────────────────────────
class AudioManager:
    """Windows 音频输出设备管理（基于 pycaw）"""

    @staticmethod
    def _ensure_com_init():
        """确保当前线程的 COM 已初始化（使用 ctypes 底层调用）"""
        import ctypes
        Ole32 = ctypes.WinDLL('ole32')
        Ole32.CoInitializeEx(None, 0)  # 0 = COINIT_APARTMENTTHREADED，无论是否已初始化都不抛异常

    @staticmethod
    def list_devices(output_only=True):
        """
        列出所有音频设备。
        :param output_only: True=只显示输出设备，False=显示所有
        :return: [(device_obj, friendly_name, state, device_id), ...]
        """
        AudioManager._ensure_com_init()
        all_devs = AudioUtilities.GetAllDevices()
        result = []
        for dev in all_devs:
            # 判断是否为输出设备（数据流为0=render, 1=capture）
            # pycaw GetAllDevices 返回所有设备，需要过滤
            try:
                state = dev.state
                name = dev.FriendlyName
                dev_id = dev.id
            except Exception:
                continue
            # 简单过滤：输出设备名称通常包含"扬声器""Headphones""Speaker""HDMI"等
            # 输入设备名称通常包含"麦克风""Microphone"等
            if output_only:
                lname = name.lower()
                skip_kw = ["麦克风", "microphone", "aux", "线路输入"]
                if any(kw.lower() in lname for kw in skip_kw):
                    continue
            result.append((dev, name, state, dev_id))
        return result

    @staticmethod
    def set_default_device(device_id: str, role: int = 0):
        """
        切换默认音频播放设备。
        :param device_id: 设备ID（AudioDevice.id）
        :param role: 0=eConsole, 1=eMultimedia, 2=eCommunications
        """
        role_map = {0: ERole.eConsole, 1: ERole.eMultimedia, 2: ERole.eCommunications}
        er = role_map.get(role, ERole.eConsole)
        print(f"[AudioManager] SetDefaultDevice called: id={device_id}, role={er}")
        try:
            AudioUtilities.SetDefaultDevice(device_id, [er])
            print("[AudioManager] SetDefaultDevice succeeded")
            return True
        except Exception as e:
            print(f"[AudioManager] SetDefaultDevice exception: {e}")
            return False

    @staticmethod
    @staticmethod
    def switch_by_keyword(keyword: str, role: int = 0):
        """
        按关键词切换默认设备。
        遍历所有输出设备，匹配名称包含 keyword 的第一个设备。
        :return: (成功 bool, 设备名称 str)
        """
        AudioManager._ensure_com_init()
        devs = AudioManager.list_devices(output_only=True)
        keyword_lower = keyword.lower()

        # 第一轮：优先找 Active 状态的设备
        for dev, name, state, dev_id in devs:
            if keyword_lower in name.lower():
                if state == AudioDeviceState.Active:
                    success = AudioManager.set_default_device(dev_id, role)
                    if success:
                        return True, name
                # 非 Active 但关键词匹配的，记录下来作兜底
                else:
                    print(f"[AudioManager] 设备 '{name}' 状态={state}，暂存作兜底")

        # 第二轮：没找到 Active 的，用 NotPresent 的设备（兜底）
        for dev, name, state, dev_id in devs:
            if keyword_lower in name.lower():
                if state != AudioDeviceState.Active:
                    success = AudioManager.set_default_device(dev_id, role)
                    if success:
                        return True, f"{name} (兜底)"
                    else:
                        return False, name

        # 第三轮：模糊匹配（关键词的每个词都在名称中）
        for dev, name, state, dev_id in devs:
            words = keyword_lower.split()
            if all(w in name.lower() for w in words):
                if state == AudioDeviceState.NotPresent or state == AudioDeviceState.Disabled:
                    continue
                success = AudioManager.set_default_device(dev_id, role)
                if success:
                    return True, name
                return False, name

        return False, ""

    @staticmethod
    def print_devices():
        """打印所有音频设备（带状态颜色）"""
        devs = AudioManager.list_devices(output_only=False)
        print(f"\n{'─' * 60}")
        print(f"{'音频设备列表':^60}")
        print(f"{'─' * 60}")
        print(f"{'#':<4} {'状态':<12} {'设备名称'}")
        print(f"{'─' * 60}")
        for i, (dev, name, state, dev_id) in enumerate(devs):
            state_str = str(state).split(".")[-1]  # e.g. "Active"
            if state == AudioDeviceState.Active:
                state_str = f"\033[92m{state_str}\033[0m"  # 绿色
            elif state == AudioDeviceState.Unplugged:
                state_str = f"\033[93m{state_str}\033[0m"  # 黄色
            elif state == AudioDeviceState.NotPresent:
                state_str = f"\033[90m{state_str}\033[0m"  # 灰色
            print(f"{i:<4} {state_str:<24} {name}")
        print(f"{'─' * 60}\n")


# ── 进程监控器 ───────────────────────────────────────────────
class GameMonitor:
    """
    监控指定进程的出现/退出。
    """

    def __init__(self, process_names: list, on_start=None, on_exit=None, exclude_names: list = None):
        self.process_names = [p.lower().strip() for p in process_names]
        self.exclude_names = [e.lower().strip() for e in (exclude_names or [])]
        self.on_start = on_start
        self.on_exit = on_exit
        self.running = False
        self._thread = None
        self._game_active = False  # 游戏当前是否在运行

    def _match(self, proc_name: str) -> bool:
        """检查进程名是否匹配（模糊匹配，且不在排除列表中）"""
        pn = proc_name.lower()
        # 先排除
        for ex in self.exclude_names:
            if ex in pn or pn in ex:
                return False
        # 再匹配
        for kw in self.process_names:
            if kw in pn or pn in kw:
                return True
        return False

    def _scan_loop(self):
        """每 2 秒扫描一次进程列表"""
        print(f"[监控] 监听进程：{self.process_names}，每 2 秒轮询")

        while self.running:
            time.sleep(2)

            # 检查目标进程是否在运行
            found = False
            try:
                for proc in psutil.process_iter(["pid", "name"]):
                    try:
                        if self._match(proc.info["name"]):
                            found = True
                            break
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        continue
            except Exception as e:
                print(f"[监控] 扫描进程时出错：{e}")

            # 状态变化检测
            if found and not self._game_active:
                self._game_active = True
                print(f"\n★★★ 游戏已启动 ★★★")
                if self.on_start:
                    self.on_start()
            elif not found and self._game_active:
                self._game_active = False
                print(f"\n☆☆☆ 游戏已退出 ☆☆☆")
                if self.on_exit:
                    self.on_exit()

        print("[监控] 监控线程已结束")

    def start(self):
        if self.running:
            print("[监控] 已在运行")
            return
        self.running = True
        self._thread = threading.Thread(target=self._scan_loop, daemon=True)
        self._thread.start()
        print("[监控] 已启动（后台运行）")

    def stop(self):
        self.running = False
        if self._thread:
            self._thread.join(timeout=3)
        print("[监控] 已停止")


# ── 主程序 ───────────────────────────────────────────────────
def main():
    print()
    print("=" * 60)
    print("    🎮 三角洲音频自动切换工具 v2")
    print("    游戏启动 → 耳机  |  游戏退出 → 扬声器")
    print("=" * 60)

    # ── 1. 显示设备列表 ──────────────────────────────────────
    AudioManager.print_devices()

    # ── 2. 确认设备关键词 ─────────────────────────────────────
    # 根据用户截图配置：
    #   耳机 = 扬声器 (USB Audio Device)  → 打开三角洲时切换
    #   外放 = Mi Monitor (NVIDIA HDMI)   → 关闭三角洲时切换
    HEADPHONE_KW = "USB Audio Device"   # 耳机（游戏用）
    SPEAKER_KW   = "Mi Monitor"         # 外放（显示器音箱）

    print(f"耳机关键词  ：{HEADPHONE_KW}")
    print(f"扬声器关键词：{SPEAKER_KW}")
    print()

    # ── 3. 确认游戏进程名 ─────────────────────────────────────
    # WeGame 版三角洲（Delta Force）
    # 安装目录：D:\WeGameApps\rail_apps\DeltaForce(2001918)
    # ！！！重要：只监控 DeltaForce 主进程，不监控 WeGame
    # 实际找到的进程名：DeltaForceClient-Win64-Shipping.exe
    GAME_PROCESS_NAMES = [
        "DeltaForceClient-Win64-Shipping",  # 主游戏进程（精确）
    ]

    # 排除列表（名称含 DeltaForce 但不是游戏主进程）
    GAME_EXCLUDE_NAMES = [
        "delta_force_launcher",   # 启动器（不是游戏）
        "icreateDf",              # 创作工具（不是游戏）
        "recorder",               # 录屏工具（不是游戏）
        "UnrealCEFSubProcess",    # CEF子进程（内置浏览器，不是游戏）
    ]
    print(f"监控进程名：{GAME_PROCESS_NAMES}")
    print()

    # ── 4. 启动监控 ───────────────────────────────────────────
    def on_game_start():
        success, name = AudioManager.switch_by_keyword(HEADPHONE_KW)
        if success:
            print(f"[已切换] 音频已切换到耳机：{name}")
        else:
            print(f"[失败] 未能切换到耳机，请检查关键词是否正确")

    def on_game_exit():
        print("[调试] 开始切换扬声器...")
        devs = AudioManager.list_devices(output_only=True)
        print(f"[调试] 当前输出设备：{[n for _, n, s, _ in devs]}")
        success, name = AudioManager.switch_by_keyword(SPEAKER_KW)
        if success:
            print(f"[已切换] 音频已切换到扬声器：{name}")
        else:
            print(f"[失败] 未能切换到扬声器，请检查关键词是否正确")

    monitor = GameMonitor(
        process_names=GAME_PROCESS_NAMES,
        on_start=on_game_start,
        on_exit=on_game_exit,
        exclude_names=GAME_EXCLUDE_NAMES,
    )

    # 优雅退出处理
    def signal_handler(sig, frame):
        print("\n\n[退出] 正在停止监控...")
        monitor.stop()
        print("[完成] 再见！")
        sys.exit(0)

    signal.signal(signal.SIGINT, signal_handler)

    try:
        monitor.start()
        print("\n✅ 运行中，按 Ctrl+C 退出...\n")
        # 保持主线程存活
        while monitor.running:
            time.sleep(5)
            # 定期打印一次当前默认设备（调试用）
            # devs = AudioManager.list_devices(output_only=True)
            # active = [n for _, n, s, _ in devs if s == AudioDeviceState.Active]
            # print(f"[状态] 当前活跃输出设备：{active}")
    except Exception as e:
        print(f"[错误] {e}")
        monitor.stop()


if __name__ == "__main__":
    # 检查管理员权限（切换音频设备需要）
    import ctypes
    try:
        is_admin = ctypes.windll.shell32.IsUserAnAdmin()
    except Exception:
        is_admin = False

    if not is_admin:
        print("=" * 60)
        print("⚠️  提示：切换音频设备建议使用管理员权限运行")
        print("   右键 → 以管理员身份运行 → python audio_switcher.py")
        print("=" * 60)
        print()

    main()
