# -*- coding: utf-8 -*-
"""
HJ212-2017 协议模拟器 - 启动入口
一键启动 TCP 服务端 + Web 管理控制台
"""

import sys
import os
import logging
import threading

# 确保当前目录在路径中
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config
from data_manager import DataManager
from server import HJ212Server
from web_console import start_web_console
from persistence import apply_state_to_config, apply_state_to_datamanager


def setup_logging():
    """配置日志"""
    log_format = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # 控制台输出
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(log_format)

    # 文件输出
    file_handler = logging.FileHandler(config.LOG_FILE, encoding="utf-8")
    file_handler.setFormatter(log_format)

    root_logger = logging.getLogger()
    root_logger.setLevel(getattr(logging, config.LOG_LEVEL))
    root_logger.addHandler(console_handler)
    root_logger.addHandler(file_handler)

    # 静默Flask的Werkzeug日志
    logging.getLogger("werkzeug").setLevel(logging.WARNING)


def print_banner():
    """打印启动横幅"""
    banner = r"""
╔══════════════════════════════════════════════════════════╗
║         HJ212-2017 污染物在线监控协议模拟器              ║
║         Data Transmission Standard Simulator             ║
╠══════════════════════════════════════════════════════════╣
║  协议服务端:  {host}:{port:<5}                              ║
║  Web控制台:   http://localhost:{web_port}                    ║
║  系统编码ST:  {st}                                          ║
║  设备标识MN:  {mn}                                ║
╚══════════════════════════════════════════════════════════╝
""".format(
        host=config.SERVER_HOST,
        port=config.SERVER_PORT,
        web_port=config.WEB_PORT,
        st=config.ST,
        mn=config.MN,
    )
    print(banner)


def main():
    """主函数"""
    setup_logging()
    logger = logging.getLogger("Main")

    # 从持久化文件恢复运行时状态（覆盖 config.py 默认值）
    apply_state_to_config()
    logger.info(f"设备参数: ST={config.ST}, MN={config.MN}, PW={config.PW}")

    print_banner()

    # 初始化数据管理器
    logger.info("正在初始化数据管理器...")
    data_manager = DataManager()
    # 从持久化文件恢复因子值
    apply_state_to_datamanager(data_manager)
    logger.info(f"已加载 {len(config.FACTORS)} 个监测因子")

    # 初始化HJ212服务端
    logger.info("正在启动HJ212协议服务端...")
    server = HJ212Server(data_manager)
    server.start()

    # 启动Web管理控制台（阻塞）
    logger.info("正在启动Web管理控制台...")
    try:
        start_web_console(data_manager, server)
    except KeyboardInterrupt:
        pass
    finally:
        logger.info("正在停止服务...")
        server.stop()
        logger.info("服务已停止")


if __name__ == "__main__":
    main()
