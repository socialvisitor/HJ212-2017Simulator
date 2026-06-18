# -*- coding: utf-8 -*-
"""
HJ212-2017 协议模拟器 - 测试客户端
用于测试模拟器功能，发送HJ212报文并显示响应
"""

import socket
import sys
import time
from datetime import datetime


def send_packet(host: str, port: int, packet: str, timeout: float = 5.0) -> tuple:
    """发送HJ212报文并接收响应"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect((host, port))
            s.sendall(packet.encode("ascii"))

            time.sleep(0.5)
            response = b""
            try:
                while True:
                    chunk = s.recv(4096)
                    if not chunk:
                        break
                    response += chunk
                    if b"\r\n" in response:
                        break
            except socket.timeout:
                pass

            return True, response.decode("ascii", errors="replace") if response else "(无响应)"
    except ConnectionRefusedError:
        return False, "连接被拒绝 - 请确认模拟器已启动"
    except socket.timeout:
        return False, "连接超时"
    except Exception as e:
        return False, str(e)


def build_query_packet(cn: str = "2011", mn: str = "TEST_CLIENT") -> str:
    """构建查询报文"""
    from protocol import build_packet, generate_qn
    return build_packet(
        st="39", cn=cn, mn=mn, pw="123456", flag="5",
        qn=generate_qn(),
    )


def main():
    host = "127.0.0.1"
    port = 8091

    if len(sys.argv) > 1:
        host = sys.argv[1]
    if len(sys.argv) > 2:
        port = int(sys.argv[2])

    print(f"HJ212 测试客户端 -> {host}:{port}")
    print("=" * 60)

    # 测试命令列表
    test_commands = [
        ("2011", "实时数据"),
        ("2051", "分钟数据"),
        ("2061", "小时数据"),
        ("2031", "日历史数据"),
    ]

    for cn, name in test_commands:
        print(f"\n>>> 查询{name} (CN={cn})")
        packet = build_query_packet(cn)
        print(f"发送: {packet.strip()}")
        ok, resp = send_packet(host, port, packet)
        if ok:
            print(f"响应: {resp.strip()}")
        else:
            print(f"错误: {resp}")
        time.sleep(0.5)

    print("\n" + "=" * 60)
    print("测试完成")


if __name__ == "__main__":
    main()
