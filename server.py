# -*- coding: utf-8 -*-
"""
HJ212-2017 协议模拟器 - TCP服务端
负责接收客户端连接，解析HJ212协议报文并响应
"""

import socket
import threading
import logging
from datetime import datetime
from typing import Dict, Optional, Set, Tuple

import config
from protocol import (
    parse_packet,
    extract_command_info,
    build_packet,
    build_cp_realtime,
    build_cp_statistical,
    build_ack_response,
    generate_qn,
    get_cn_name,
    crc16_hex,
    CN_QUERY_REALTIME,
    CN_QUERY_MINUTE,
    CN_QUERY_HOUR,
    CN_QUERY_DAILY,
    CN_SET_SAMPLING,
    CN_SET_PARAMS,
    CN_EXEC_RESULT,
    CN_DATA_ACK,
)
from data_manager import DataManager

logger = logging.getLogger("HJ212.Server")


class ConnectionInfo:
    """客户端连接信息"""

    def __init__(self, addr: Tuple[str, int], conn_id: int):
        self.addr = addr
        self.conn_id = conn_id
        self.connected_at = datetime.now()
        self.total_packets = 0
        self.last_active = datetime.now()


class HJ212Server:
    """HJ212-2017协议模拟服务端"""

    def __init__(self, data_manager: DataManager):
        self.data_manager = data_manager
        self.host = config.SERVER_HOST
        self.port = config.SERVER_PORT

        self._server_socket: Optional[socket.socket] = None
        self._running = False
        self._connections: Dict[int, socket.socket] = {}
        self._conn_info: Dict[int, ConnectionInfo] = {}
        self._conn_id_counter = 0
        self._lock = threading.Lock()

        # 推送线程
        self._push_threads: Dict[str, threading.Thread] = {}

        # 回调：收到/发送报文通知 (用于Web展示)
        self._on_packet_received = None
        self._on_packet_sent = None

    # ==================== 公共接口 ====================

    def start(self):
        """启动服务器"""
        self._server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server_socket.bind((self.host, self.port))
        self._server_socket.listen(50)
        self._server_socket.settimeout(1.0)
        self._running = True

        logger.info(f"HJ212模拟器TCP服务端已启动 -> {self.host}:{self.port}")

        # 启动主动推送线程
        self._start_push_threads()

        # 主接受循环
        accept_thread = threading.Thread(target=self._accept_loop, daemon=True)
        accept_thread.start()

    def stop(self):
        """停止服务器"""
        self._running = False
        self._stop_push_threads()

        with self._lock:
            # 关闭所有客户端连接
            for conn in self._connections.values():
                try:
                    conn.close()
                except Exception:
                    pass
            self._connections.clear()
            self._conn_info.clear()

        if self._server_socket:
            try:
                self._server_socket.close()
            except Exception:
                pass

        logger.info("HJ212模拟器服务端已停止")

    def get_connection_list(self) -> list:
        """获取当前连接列表（用于Web展示）"""
        with self._lock:
            result = []
            for cid, info in self._conn_info.items():
                connected = cid in self._connections
                result.append({
                    "id": cid,
                    "address": f"{info.addr[0]}:{info.addr[1]}",
                    "connected": connected,
                    "connected_at": info.connected_at.strftime("%Y-%m-%d %H:%M:%S"),
                    "total_packets": info.total_packets,
                    "last_active": info.last_active.strftime("%Y-%m-%d %H:%M:%S"),
                })
            return result

    def set_packet_callback(self, callback, sent_callback=None):
        """设置报文接收/发送回调"""
        self._on_packet_received = callback
        self._on_packet_sent = sent_callback

    def push_data_now(self, cn: str = "2011"):
        """手动触发一次数据推送"""
        self._push_data(cn)

    def send_to_all(self, data: str, cn: str = "", cn_name: str = ""):
        """向所有已连接客户端发送数据，并触发回调通知"""
        sent_count = 0
        with self._lock:
            dead_conns = []
            for cid, conn in self._connections.items():
                try:
                    conn.sendall(data.encode("ascii"))
                    sent_count += 1
                except Exception as e:
                    logger.warning(f"发送数据到 {cid} 失败: {e}")
                    dead_conns.append(cid)
            for cid in dead_conns:
                self._remove_connection(cid)

        # 回调通知：推送/响应的报文
        if self._on_packet_sent and sent_count > 0:
            self._on_packet_sent({
                "time": datetime.now().strftime("%H:%M:%S.%f")[:-3],
                "cn": cn,
                "cn_name": cn_name or get_cn_name(cn),
                "direction": "SEND",
                "raw_packet": data.strip(),
                "target_count": sent_count,
            })

    # ==================== 内部实现 ====================

    def _accept_loop(self):
        """接受客户端连接的主循环"""
        while self._running:
            try:
                client_socket, addr = self._server_socket.accept()
            except socket.timeout:
                continue
            except Exception as e:
                if self._running:
                    logger.error(f"接受连接失败: {e}")
                continue

            with self._lock:
                self._conn_id_counter += 1
                cid = self._conn_id_counter
                self._connections[cid] = client_socket
                self._conn_info[cid] = ConnectionInfo(addr, cid)

            logger.info(f"新客户端连接 #{cid} -> {addr[0]}:{addr[1]}")

            # 为每个客户端创建处理线程
            client_thread = threading.Thread(
                target=self._handle_client,
                args=(client_socket, addr, cid),
                daemon=True,
            )
            client_thread.start()

    def _handle_client(self, client_socket: socket.socket, addr, cid: int):
        """处理单个客户端连接"""
        client_socket.settimeout(60.0)
        buffer = b""

        try:
            while self._running and cid in self._connections:
                try:
                    data = client_socket.recv(4096)
                except socket.timeout:
                    continue
                except Exception:
                    break

                if not data:
                    break

                buffer += data
                # 尝试解析完整的报文（以\r\n结尾）
                while b"\r\n" in buffer:
                    idx = buffer.find(b"\r\n") + 2
                    packet_bytes = buffer[:idx]
                    buffer = buffer[idx:]

                    with self._lock:
                        if cid in self._conn_info:
                            self._conn_info[cid].total_packets += 1
                            self._conn_info[cid].last_active = datetime.now()

                    self._process_packet(packet_bytes, addr, cid)

        except Exception as e:
            logger.debug(f"客户端 #{cid} 处理异常: {e}")
        finally:
            self._remove_connection(cid)
            try:
                client_socket.close()
            except Exception:
                pass
            logger.info(f"客户端 #{cid} 已断开 -> {addr[0]}:{addr[1]}")

    def _process_packet(self, packet_bytes: bytes, addr, cid: int):
        """处理接收到的HJ212报文"""
        parsed = parse_packet(packet_bytes)

        if parsed is None:
            logger.debug(f"收到无效报文 #{cid}: {packet_bytes[:50]}")
            return

        info = extract_command_info(parsed)
        cn = info["CN"]
        cn_name = get_cn_name(cn)
        crc_ok = "✓" if info["crc_valid"] else "✗"

        logger.info(
            f"收到报文 #{cid} [{cn_name}] CN={cn} MN={info['MN']} CRC={crc_ok}"
        )

        if config.LOG_LEVEL == "DEBUG":
            logger.debug(f"报文内容: {parsed.get('data_segment', '')[:200]}")

        # 回调通知（用于Web界面）
        if self._on_packet_received:
            raw_text = packet_bytes.decode("ascii", errors="replace").strip()
            self._on_packet_received({
                "conn_id": cid,
                "address": f"{addr[0]}:{addr[1]}",
                "time": datetime.now().strftime("%H:%M:%S.%f")[:-3],
                "cn": cn,
                "cn_name": cn_name,
                "mn": info["MN"],
                "crc_valid": info["crc_valid"],
                "direction": "RECV",
                "raw_packet": raw_text,
            })

        # 根据命令码处理
        if config.AUTO_RESPOND:
            response = self._generate_response(info)
            if response:
                try:
                    with self._lock:
                        if cid in self._connections:
                            self._connections[cid].sendall(response.encode("ascii"))
                    logger.debug(f"响应 #{cid} [{cn_name}]: {response[:100]}")

                    # 回调通知发送的响应报文
                    if self._on_packet_sent:
                        self._on_packet_sent({
                            "time": datetime.now().strftime("%H:%M:%S.%f")[:-3],
                            "cn": cn,
                            "cn_name": cn_name,
                            "direction": "SEND",
                            "raw_packet": response.strip(),
                            "target_conn": cid,
                            "target_addr": f"{addr[0]}:{addr[1]}",
                        })
                except Exception as e:
                    logger.warning(f"响应发送失败 #{cid}: {e}")

    def _generate_response(self, info: Dict) -> Optional[str]:
        """
        根据收到的命令生成响应报文
        """
        cn = info["CN"]
        qn = info["QN"]

        # 根据命令类型返回对应数据
        if cn == CN_QUERY_REALTIME:  # 2011 - 取实时数据
            return self._build_realtime_response(qn)
        elif cn == CN_QUERY_MINUTE:  # 2051 - 取分钟数据
            return self._build_minute_response(qn)
        elif cn == CN_QUERY_HOUR:  # 2061 - 取小时数据
            return self._build_hour_response(qn)
        elif cn == CN_QUERY_DAILY:  # 2031 - 取日数据
            return self._build_daily_response(qn)
        elif cn == CN_SET_SAMPLING:  # 1011 - 提取采样时间
            return self._build_set_response(qn)
        elif cn == CN_SET_PARAMS:  # 1013 - 设置参数
            return self._build_set_response(qn)
        elif cn.startswith("90"):  # 应答类命令，不需要再应答
            return None
        else:
            # 其他命令返回通用应答
            if info["Flag"] in ("5", "7", "9"):  # 需要应答
                return build_ack_response(qn)
            return None

    def _build_realtime_response(self, qn: str) -> str:
        """构建实时数据应答报文"""
        data = self.data_manager.get_realtime_data()
        cp = self._build_cp_with_data(data, cn="2011")
        return build_packet(
            st=config.ST, cn="2011", mn=config.MN, pw=config.PW,
            flag="4", qn=qn, cp_data=cp,
        )

    def _build_minute_response(self, qn: str) -> str:
        """构建分钟数据应答报文"""
        data = self.data_manager.get_statistical_data()
        cp = build_cp_statistical(data)
        return build_packet(
            st=config.ST, cn="2051", mn=config.MN, pw=config.PW,
            flag="4", qn=qn, cp_data=cp,
        )

    def _build_hour_response(self, qn: str) -> str:
        """构建小时数据应答报文"""
        data = self.data_manager.get_statistical_data()
        cp = build_cp_statistical(data)
        return build_packet(
            st=config.ST, cn="2061", mn=config.MN, pw=config.PW,
            flag="4", qn=qn, cp_data=cp,
        )

    def _build_daily_response(self, qn: str) -> str:
        """构建日数据应答报文"""
        data = self.data_manager.get_statistical_data()
        cp = build_cp_statistical(data)
        return build_packet(
            st=config.ST, cn="2031", mn=config.MN, pw=config.PW,
            flag="4", qn=qn, cp_data=cp,
        )

    def _build_set_response(self, qn: str) -> str:
        """构建设置类命令应答"""
        return build_ack_response(qn)

    def _build_cp_with_data(self, data: dict, cn: str = "2011",
                            is_statistical: bool = False) -> str:
        """构建CP段，兼容实时数据和统计数据"""
        data_time = datetime.now().strftime("%Y%m%d%H%M%S")
        parts = []

        for key in sorted(data.keys()):
            parts.append(f"{key}={data[key]}")

        # 添加Flag
        if not is_statistical:
            flag_set = set()
            for key in data.keys():
                if "-" in key:
                    base = key.rsplit("-", 1)[0]
                    flag_set.add(base)
            for base in sorted(flag_set):
                flag_key = f"{base}-Flag"
                if flag_key not in data:
                    parts.append(f"{flag_key}=N")

        parts.insert(0, f"DataTime={data_time}")
        return ";".join(parts)

    # ==================== 主动推送 ====================

    def _start_push_threads(self):
        """启动主动推送线程"""
        if config.PUSH_INTERVAL_REALTIME > 0:
            t = threading.Thread(
                target=self._push_loop,
                args=("2011", config.PUSH_INTERVAL_REALTIME),
                daemon=True,
            )
            t.start()
            self._push_threads["2011"] = t

        if config.PUSH_INTERVAL_MINUTE > 0:
            t = threading.Thread(
                target=self._push_loop,
                args=("2051", config.PUSH_INTERVAL_MINUTE),
                daemon=True,
            )
            t.start()
            self._push_threads["2051"] = t

        if config.PUSH_INTERVAL_HOUR > 0:
            t = threading.Thread(
                target=self._push_loop,
                args=("2061", config.PUSH_INTERVAL_HOUR),
                daemon=True,
            )
            t.start()
            self._push_threads["2061"] = t

    def _stop_push_threads(self):
        """停止所有推送线程"""
        self._push_threads.clear()

    def _push_loop(self, cn: str, interval: int):
        """推送循环"""
        logger.info(f"启动主动推送: CN={cn}, 间隔={interval}秒")
        while self._running:
            # 等待间隔，但每秒检查一次运行状态
            for _ in range(interval):
                if not self._running:
                    return
                threading.Event().wait(1)
            if self._running:
                self._push_data(cn)

    def _push_data(self, cn: str):
        """推送一次数据到所有连接的客户端"""
        with self._lock:
            if not self._connections:
                return

        try:
            if cn == "2011":
                data = self.data_manager.get_realtime_data()
                cp = self._build_cp_with_data(data, cn="2011")
            elif cn in ("2051", "2061", "2031"):
                data = self.data_manager.get_statistical_data()
                cp = build_cp_statistical(data)
            else:
                return

            packet = build_packet(
                st=config.ST, cn=cn, mn=config.MN, pw=config.PW,
                flag="5", cp_data=cp,
            )

            self.send_to_all(packet, cn=cn, cn_name=get_cn_name(cn))

        except Exception as e:
            logger.error(f"推送数据失败 CN={cn}: {e}")

    # ==================== 连接管理 ====================

    def _remove_connection(self, cid: int):
        """移除客户端连接"""
        with self._lock:
            if cid in self._connections:
                del self._connections[cid]
            # 保留conn_info用于历史记录
