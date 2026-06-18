# -*- coding: utf-8 -*-
"""
HJ212-2017 协议模拟器 - 数据管理模块
负责模拟数据生成、存储、修改
"""

import random
import threading
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import config
from persistence import save_state


class DataManager:
    """数据管理器，管理所有模拟因子数据"""

    def __init__(self):
        self._lock = threading.Lock()

        # 当前各因子实时值 {因子编码: float}
        self._values: Dict[str, float] = {}

        # 因子元信息 (name, unit)
        self._factor_meta: Dict[str, Dict] = {}

        # 历史统计记录 (用于分钟/小时数据模拟)
        # {因子编码: [(min, avg, max), ...]}
        self._history: Dict[str, List[Tuple[float, float, float]]] = {}

        # 初始化因子数据
        self._init_factors()

        # 推送状态
        self.push_enabled = True
        self.push_realtime_enabled = bool(config.PUSH_INTERVAL_REALTIME > 0)
        self.push_minute_enabled = bool(config.PUSH_INTERVAL_MINUTE > 0)
        self.push_hour_enabled = bool(config.PUSH_INTERVAL_HOUR > 0)

    def _init_factors(self):
        """从配置初始化因子数据"""
        for code, info in config.FACTORS.items():
            self._factor_meta[code] = {
                "name": info.get("name", code),
                "unit": info.get("unit", ""),
            }
            self._values[code] = info.get("default", 0.0)
            self._history[code] = []

    # ==================== 数据读取 ====================

    def get_realtime_data(self) -> Dict[str, str]:
        """
        获取实时数据，返回适合构建CP段的字典
        {因子编码-Rtd: 值字符串}
        """
        with self._lock:
            result = {}
            for code in self._values:
                # 添加随机波动
                base_val = self._values[code]
                jitter = 1.0 + config.DATA_JITTER * (random.random() * 2 - 1)
                val = base_val * jitter
                result[f"{code}-Rtd"] = f"{val:.2f}"
            return result

    def get_statistical_data(self) -> Dict[str, Tuple[str, str, str]]:
        """
        获取统计数据，用于CN=2051/2061构建CP段
        {因子编码: (最小值, 平均值, 最大值)}
        """
        with self._lock:
            result = {}
            for code in self._values:
                base_val = self._values[code]
                # 模拟 Min < Avg < Max
                min_val = base_val * (0.85 + random.random() * 0.05)   # 85%-90%
                avg_val = base_val * (0.95 + random.random() * 0.10)   # 95%-105%
                max_val = base_val * (1.05 + random.random() * 0.10)   # 105%-115%
                result[code] = (
                    f"{min_val:.2f}",
                    f"{avg_val:.2f}",
                    f"{max_val:.2f}",
                )
            return result

    def get_all_values(self) -> Dict[str, Dict]:
        """
        获取所有因子值及元信息，用于Web展示
        """
        with self._lock:
            result = {}
            for code in self._values:
                result[code] = {
                    "name": self._factor_meta.get(code, {}).get("name", code),
                    "unit": self._factor_meta.get(code, {}).get("unit", ""),
                    "value": self._values[code],
                }
            return result

    def get_value(self, code: str) -> Optional[float]:
        """获取单个因子值"""
        return self._values.get(code)

    # ==================== 数据修改 ====================

    def set_value(self, code: str, value: float, persist: bool = True) -> bool:
        """设置单个因子值"""
        with self._lock:
            if code in self._values:
                self._values[code] = value
                if persist:
                    self._save_factors()
                return True
            return False

    def set_values(self, values: Dict[str, float], persist: bool = True) -> int:
        """批量设置因子值，返回成功设置的数量"""
        count = 0
        with self._lock:
            for code, val in values.items():
                if code in self._values:
                    self._values[code] = val
                    count += 1
            if persist and count > 0:
                self._save_factors()
        return count

    def set_all_zero(self):
        """将所有因子值设为0"""
        with self._lock:
            for code in self._values:
                self._values[code] = 0.0
            self._save_factors()

    def set_all_default(self):
        """将所有因子值恢复为默认值"""
        with self._lock:
            for code, info in config.FACTORS.items():
                self._values[code] = info.get("default", 0.0)
            self._save_factors()

    def add_jitter(self, code: str, amount: float) -> Optional[float]:
        """对指定因子添加波动值"""
        with self._lock:
            if code in self._values:
                self._values[code] += amount
                self._values[code] = max(0, self._values[code])
                self._save_factors()
                return self._values[code]
        return None

    def _save_factors(self):
        """将当前因子值持久化到文件"""
        try:
            save_state(factors=dict(self._values))
        except Exception:
            pass  # 持久化失败不影响正常运行

    # ==================== 因子信息 ====================

    def get_factor_list(self) -> List[Dict]:
        """获取因子列表（供Web展示）"""
        with self._lock:
            return [
                {
                    "code": code,
                    "name": meta["name"],
                    "unit": meta["unit"],
                    "value": self._values.get(code, 0.0),
                }
                for code, meta in self._factor_meta.items()
            ]

    def get_factor_meta(self) -> Dict[str, Dict]:
        """获取因子元信息"""
        return dict(self._factor_meta)

    # ==================== 统计信息 ====================

    def get_stats(self) -> Dict:
        """获取模拟器统计信息"""
        with self._lock:
            return {
                "factor_count": len(self._values),
                "push_enabled": self.push_enabled,
                "push_realtime": self.push_realtime_enabled,
                "push_minute": self.push_minute_enabled,
                "push_hour": self.push_hour_enabled,
            }
