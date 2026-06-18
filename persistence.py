# -*- coding: utf-8 -*-
"""
HJ212-2017 协议模拟器 - 持久化模块
将运行时状态（设备参数、因子数值）保存到 JSON 文件，重启后自动恢复。
"""

import json
import os
import threading
from typing import Dict, Optional

# 持久化文件路径，与 config.py 同目录
_STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hj212_state.json")
_lock = threading.Lock()


def load_state() -> Dict:
    """
    从 JSON 文件加载持久化状态。

    返回格式:
    {
        "device": {"ST": "39", "MN": "SIMULATOR001", "PW": "123456"},
        "factors": {"a01001": 25.0, "a01002": 60.0, ...}
    }
    文件不存在时返回空字典。
    """
    with _lock:
        if not os.path.exists(_STATE_FILE):
            return {}
        try:
            with open(_STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except (json.JSONDecodeError, IOError):
            pass
    return {}


def save_state(device: Optional[Dict[str, str]] = None,
               factors: Optional[Dict[str, float]] = None):
    """
    持久化保存状态。传 None 的字段保持文件中的旧值不变。

    参数:
        device:  {'ST': '39', 'MN': 'xxx', 'PW': '123456'} 或 None
        factors: {'a01001': 25.0, ...} 或 None
    """
    with _lock:
        # 先加载已有状态
        current = {}
        if os.path.exists(_STATE_FILE):
            try:
                with open(_STATE_FILE, "r", encoding="utf-8") as f:
                    current = json.load(f)
            except (json.JSONDecodeError, IOError):
                current = {}

        if not isinstance(current, dict):
            current = {}

        # 合并 device
        if device is not None:
            if "device" not in current:
                current["device"] = {}
            current["device"].update(device)

        # 合并 factors
        if factors is not None:
            if "factors" not in current:
                current["factors"] = {}
            current["factors"].update(factors)

        try:
            with open(_STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(current, f, ensure_ascii=False, indent=2)
        except IOError:
            pass


def apply_state_to_config():
    """
    将持久化状态中的 device 信息应用到 config 模块（仅在启动时调用）。
    """
    import config
    state = load_state()
    device = state.get("device", {})
    if isinstance(device, dict):
        if "ST" in device:
            config.ST = str(device["ST"])
        if "MN" in device:
            config.MN = str(device["MN"])
        if "PW" in device:
            config.PW = str(device["PW"])


def apply_state_to_datamanager(data_manager):
    """
    将持久化状态中的 factors 信息注入 DataManager（仅在启动时调用）。

    参数:
        data_manager: DataManager 实例
    """
    state = load_state()
    factors = state.get("factors", {})
    if isinstance(factors, dict) and factors:
        data_manager.set_values(factors, persist=False)
