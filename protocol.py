# -*- coding: utf-8 -*-
"""
HJ212-2017 协议编解码模块
实现CRC16校验、报文构建与解析
"""

import re
import struct
from datetime import datetime
from typing import Dict, Optional, Tuple


# ==================== CRC16 校验 ====================

def crc16(data: bytes) -> int:
    """
    HJ212协议使用的CRC16校验算法 (Modbus CRC16)
    多项式: 0xA001, 初始值: 0xFFFF
    """
    crc_reg = 0xFFFF
    for byte in data:
        crc_reg = (crc_reg >> 8) ^ byte
        for _ in range(8):
            check = crc_reg & 0x0001
            crc_reg >>= 1
            if check == 0x0001:
                crc_reg ^= 0xA001
    return crc_reg


def crc16_hex(data: bytes) -> str:
    """返回4位大写十六进制CRC校验码"""
    return f"{crc16(data):04X}"


# ==================== 报文构建 ====================

def build_packet(
    st: str,
    cn: str,
    mn: str,
    pw: str,
    flag: str = "5",
    qn: Optional[str] = None,
    cp_data: Optional[str] = None,
    pnum: Optional[int] = None,
    pno: Optional[int] = None,
) -> str:
    """
    构建HJ212-2017协议报文

    报文格式:
        ##{长度}{数据段}{CRC}\r\n

    参数:
        st:  系统编码 (如 "39")
        cn:  命令编码 (如 "2011"实时数据, "2051"分钟数据, "2061"小时数据)
        mn:  设备唯一标识
        pw:  访问密码
        flag: 标志位
        qn:  请求编码 (默认自动生成时间戳)
        cp_data: CP指令参数字符串 (不含&&包裹符)
        pnum: 总包数 (分包时使用)
        pno:  包号 (分包时使用)

    返回:
        完整的HJ212协议报文字符串
    """
    if qn is None:
        qn = datetime.now().strftime("%Y%m%d%H%M%S") + "001"

    # 构建数据段
    segments = [
        f"QN={qn}",
        f"ST={st}",
        f"CN={cn}",
        f"PW={pw}",
        f"MN={mn}",
        f"Flag={flag}",
    ]

    if pnum is not None:
        segments.append(f"PNUM={pnum}")
    if pno is not None:
        segments.append(f"PNO={pno}")

    if cp_data:
        segments.append(f"CP=&&{cp_data}&&")

    data_segment = ";".join(segments)
    data_len = len(data_segment)
    length_str = f"{data_len:04d}"

    # 计算CRC (对数据段计算)
    crc = crc16_hex(data_segment.encode("ascii"))

    packet = f"##{length_str}{data_segment}{crc}\r\n"
    return packet


def build_cp_realtime(data_items: Dict[str, str], data_time: Optional[str] = None) -> str:
    """
    构建实时数据 CP 段 (CN=2011)

    格式: DataTime=YYYYMMDDHHMMSS;因子-Rtd=值,因子-Flag=状态;...

    参数:
        data_items: {因子编码: 值} 如 {"a34004-Rtd": "45.2", "a01001-Rtd": "25.0"}
        data_time: 数据时间 (默认当前时间)

    返回:
        CP数据字符串 (不含&&包裹符)
    """
    if data_time is None:
        data_time = datetime.now().strftime("%Y%m%d%H%M%S")

    parts = [f"DataTime={data_time}"]
    for key, value in data_items.items():
        parts.append(f"{key}={value}")

    # 添加 Flag 标记
    flag_set = set()
    for key in data_items.keys():
        # 从 a34004-Rtd 提取 a34004
        base = key.split("-")[0]
        flag_set.add(f"{base}-Flag")

    for flag_key in sorted(flag_set):
        if flag_key not in data_items:
            parts.append(f"{flag_key}=N")

    return ";".join(parts)


def build_cp_statistical(
    data_items: Dict[str, Tuple[str, str, str]],
    data_time: Optional[str] = None,
    cn: str = "2051"
) -> str:
    """
    构建统计数据 CP 段 (CN=2051分钟/2061小时/2031日数据)

    格式: DataTime=YYYYMMDDHHMMSS;因子-Min=值,因子-Avg=值,因子-Max=值,因子-Flag=状态;...

    参数:
        data_items: {因子编码: (最小值, 平均值, 最大值)}
        data_time: 数据时间
        cn: 命令编码

    返回:
        CP数据字符串
    """
    if data_time is None:
        data_time = datetime.now().strftime("%Y%m%d%H%M%S")

    parts = [f"DataTime={data_time}"]
    for code, (min_val, avg_val, max_val) in data_items.items():
        parts.append(f"{code}-Min={min_val}")
        parts.append(f"{code}-Avg={avg_val}")
        parts.append(f"{code}-Max={max_val}")
        parts.append(f"{code}-Flag=N")

    return ";".join(parts)


def build_ack_response(qn: str) -> str:
    """
    构建应答报文 (CN=9011 执行结果应答)

    格式: ST=91;CN=9011;...;CP=&&QnRtn=1&&
    """
    cp = f"QnRtn=1"
    return build_packet(
        st="91",
        cn="9011",
        mn="CENTER",
        pw="123456",
        flag="4",
        qn=qn,
        cp_data=cp,
    )


# ==================== 报文解析 ====================

def parse_packet(packet: bytes) -> Optional[Dict]:
    """
    解析HJ212协议报文为字典

    参数:
        packet: 原始报文bytes

    返回:
        解析后的字典, 解析失败返回None
        {
            "raw": 原始报文(bytes),
            "header": "##",
            "data_length": 192,
            "data_segment": "QN=...;ST=...;...",
            "crc": "A881",
            "crc_valid": True/False,
            "QN": "...", "ST": "...", "CN": "...",
            "PW": "...", "MN": "...", "Flag": "...",
            "CP": {
                "DataTime": "...",
                "a34004-Rtd": "45.2",
                "a34004-Flag": "N",
                ...
            }
        }
    """
    try:
        text = packet.decode("ascii", errors="ignore")
    except Exception:
        return None

    # 检查包头包尾
    if not text.startswith("##") or not text.endswith("\r\n"):
        return None

    text = text.strip()
    if len(text) < 10:  # ##0000\r\n 至少10字符
        return None

    # 验证包头
    if text[:2] != "##":
        return None

    result = {"raw": packet, "header": "##"}

    # 提取数据段长度
    try:
        data_length = int(text[2:6])
    except ValueError:
        return None
    result["data_length"] = data_length

    # 提取数据段和CRC
    # 报文: ##{4位长度}{数据段}{4位CRC}\r\n
    body = text[6:]
    if len(body) < data_length + 4:
        return None

    data_segment = body[:data_length]
    crc_received = body[data_length:data_length + 4]
    result["data_segment"] = data_segment
    result["crc"] = crc_received

    # 验证CRC
    calculated_crc = crc16_hex(data_segment.encode("ascii"))
    result["crc_valid"] = (calculated_crc.upper() == crc_received.upper())

    # 解析数据段中的键值对（CP之前的部分）
    cp_start = data_segment.find("CP=&&")
    if cp_start >= 0:
        header_part = data_segment[:cp_start]
        cp_part = data_segment[cp_start:]
    else:
        header_part = data_segment
        cp_part = ""

    # 解析头部字段: QN=xxx;ST=xxx;...
    for field in header_part.split(";"):
        field = field.strip()
        if "=" in field:
            key, value = field.split("=", 1)
            result[key] = value

    # 解析CP段: CP=&&DataTime=...;因子-Rtd=值,因子-Flag=N;...&&
    if cp_part:
        # 去掉 CP=&& 和 &&
        inner = cp_part[5:]  # 去掉 "CP=&&"
        if inner.endswith("&&"):
            inner = inner[:-2]

        cp_dict = {}
        # 按分号分割各数据项
        for item in inner.split(";"):
            item = item.strip()
            if not item:
                continue
            # 检查是否包含逗号分隔 (如 a34004-Min=1,Avg=2,Max=3,Flag=N)
            if "," in item:
                # 逗号分隔的多值项，也按分号处理
                sub_items = item.split(",")
                for si in sub_items:
                    si = si.strip()
                    if "=" in si:
                        k, v = si.split("=", 1)
                        cp_dict[k] = v
            elif "=" in item:
                k, v = item.split("=", 1)
                cp_dict[k] = v

        result["CP"] = cp_dict

    return result


def extract_command_info(parsed: Dict) -> Dict:
    """
    从解析结果中提取命令信息
    """
    return {
        "QN": parsed.get("QN", ""),
        "ST": parsed.get("ST", ""),
        "CN": parsed.get("CN", ""),
        "MN": parsed.get("MN", ""),
        "PW": parsed.get("PW", ""),
        "Flag": parsed.get("Flag", ""),
        "CP": parsed.get("CP", {}),
        "crc_valid": parsed.get("crc_valid", False),
    }


# ==================== 命令码常量 ====================

# 常用命令编码
CN_QUERY_REALTIME = "2011"      # 取污染物实时数据
CN_QUERY_MINUTE = "2051"         # 取污染物分钟数据
CN_QUERY_HOUR = "2061"           # 取污染物小时数据
CN_QUERY_DAILY = "2031"          # 取污染物日历史数据
CN_SET_SAMPLING = "1011"         # 提取采样时间
CN_GET_PARAMS = "1012"           # 查询系统参数
CN_SET_PARAMS = "1013"           # 设置系统参数
CN_EXEC_RESULT = "9011"          # 执行结果应答
CN_DATA_ACK = "9014"             # 数据应答

# 命令名称映射
CN_NAMES = {
    "2011": "实时数据",
    "2051": "分钟数据",
    "2061": "小时数据",
    "2031": "日历史数据",
    "1011": "提取采样时间",
    "1012": "查询系统参数",
    "1013": "设置系统参数",
    "9011": "执行结果应答",
    "9014": "数据应答",
    "1000": "设置超时时间",
    "1062": "查询设备状态",
}


def get_cn_name(cn: str) -> str:
    """获取命令编码的中文名称"""
    return CN_NAMES.get(cn, f"未知命令({cn})")


# ==================== 工具函数 ====================

def generate_qn() -> str:
    """生成请求编码 QN (时间戳+3位序号)"""
    return datetime.now().strftime("%Y%m%d%H%M%S") + "001"
