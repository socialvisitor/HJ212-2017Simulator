# -*- coding: utf-8 -*-
"""
HJ212-2017 协议模拟器 - Web管理控制台
提供数据修改、查看连接、实时报文通信监控等功能
"""

import json
import logging
import threading
import queue
import time
from datetime import datetime

from flask import Flask, render_template, request, jsonify, Response

import config
from data_manager import DataManager
from server import HJ212Server
from persistence import save_state

logger = logging.getLogger("HJ212.WebConsole")

app = Flask(__name__, template_folder="templates")

# 全局引用（由start.py注入）
data_manager: DataManager = None
server: HJ212Server = None

# 报文日志存储（最近200条，含完整收发内容）
_packet_logs = []
_packet_logs_lock = threading.Lock()

# SSE 消息队列
_sse_queues: list = []
_sse_queues_lock = threading.Lock()
_MAX_SSE_QUEUES = 20


def on_packet_received(info: dict):
    """报文接收回调"""
    _add_log(info)


def on_packet_sent(info: dict):
    """报文发送回调（响应/主动推送）"""
    _add_log(info)


def _add_log(info: dict):
    """添加一条通信日志"""
    global _packet_logs
    entry = {
        "seq": int(time.time() * 1000),
        **info,
    }
    with _packet_logs_lock:
        _packet_logs.insert(0, entry)
        if len(_packet_logs) > 200:
            _packet_logs = _packet_logs[:200]

    # 推送到SSE队列
    _broadcast_sse(entry)


def _broadcast_sse(entry: dict):
    """向所有SSE连接广播"""
    with _sse_queues_lock:
        dead = []
        for q in _sse_queues:
            try:
                q.put_nowait(entry)
            except queue.Full:
                dead.append(q)
        for q in dead:
            _sse_queues.remove(q)


# ==================== 页面路由 ====================

@app.route("/")
def index():
    """主页面"""
    return render_template("console.html")


# ==================== SSE 实时推送 ====================

@app.route("/api/stream")
def stream():
    """Server-Sent Events 实时报文推送"""
    q = queue.Queue(maxsize=100)

    with _sse_queues_lock:
        if len(_sse_queues) >= _MAX_SSE_QUEUES:
            _sse_queues.pop(0)
        _sse_queues.append(q)

    def generate():
        try:
            # 先发送初始已有的日志
            with _packet_logs_lock:
                initial = list(reversed(_packet_logs[:30]))
            for entry in initial:
                yield f"data: {json.dumps(entry, ensure_ascii=False)}\n\n"

            # 持续监听新报文
            while True:
                try:
                    entry = q.get(timeout=15)
                    yield f"data: {json.dumps(entry, ensure_ascii=False)}\n\n"
                except queue.Empty:
                    yield ": heartbeat\n\n"
        except GeneratorExit:
            pass
        finally:
            with _sse_queues_lock:
                if q in _sse_queues:
                    _sse_queues.remove(q)

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


# ==================== API - 数据操作 ====================

@app.route("/api/factors", methods=["GET"])
def get_factors():
    """获取所有因子列表及当前值"""
    return jsonify({
        "success": True,
        "data": data_manager.get_factor_list(),
    })


@app.route("/api/factors/<code>", methods=["GET"])
def get_factor_value(code: str):
    """获取单个因子值"""
    val = data_manager.get_value(code)
    if val is None:
        return jsonify({"success": False, "message": f"因子 {code} 不存在"}), 404
    return jsonify({
        "success": True,
        "data": {"code": code, "value": val},
    })


@app.route("/api/factors/<code>", methods=["PUT"])
def set_factor_value(code: str):
    """修改单个因子值"""
    try:
        data = request.get_json()
        value = float(data.get("value", 0))
    except (TypeError, ValueError):
        return jsonify({"success": False, "message": "无效的数值"}), 400

    ok = data_manager.set_value(code, value)
    if not ok:
        return jsonify({"success": False, "message": f"因子 {code} 不存在"}), 404

    return jsonify({
        "success": True,
        "message": f"已更新 {code} = {value}",
        "data": {"code": code, "value": value},
    })


@app.route("/api/factors", methods=["PUT"])
def set_factor_values():
    """批量修改因子值"""
    try:
        data = request.get_json()
        values = {}
        for k, v in data.items():
            values[k] = float(v)
    except (TypeError, ValueError):
        return jsonify({"success": False, "message": "无效的数值"}), 400

    count = data_manager.set_values(values)
    return jsonify({
        "success": True,
        "message": f"已更新 {count} 个因子",
    })


@app.route("/api/factors/zero", methods=["POST"])
def set_all_zero():
    """全部数据归零"""
    data_manager.set_all_zero()
    return jsonify({"success": True, "message": "所有数据已归零"})


@app.route("/api/factors/default", methods=["POST"])
def reset_all_default():
    """恢复默认值"""
    data_manager.set_all_default()
    return jsonify({"success": True, "message": "所有数据已恢复默认值"})


@app.route("/api/factors/jitter/<code>", methods=["POST"])
def add_jitter(code: str):
    """对指定因子添加随机波动"""
    import random
    amount = random.uniform(-1, 1)
    new_val = data_manager.add_jitter(code, amount)
    if new_val is None:
        return jsonify({"success": False, "message": f"因子 {code} 不存在"}), 404
    return jsonify({
        "success": True,
        "message": f"已更新 {code} = {new_val:.2f}",
        "data": {"code": code, "value": new_val},
    })


# ==================== API - 状态查询 ====================

@app.route("/api/status", methods=["GET"])
def get_status():
    """获取模拟器运行状态"""
    stats = data_manager.get_stats()
    return jsonify({
        "success": True,
        "data": {
            **stats,
            "server_host": config.SERVER_HOST,
            "server_port": config.SERVER_PORT,
            "web_port": config.WEB_PORT,
            "st": config.ST,
            "mn": config.MN,
            "pw": config.PW,
            "push_interval_realtime": config.PUSH_INTERVAL_REALTIME,
            "push_interval_minute": config.PUSH_INTERVAL_MINUTE,
            "push_interval_hour": config.PUSH_INTERVAL_HOUR,
            "auto_respond": config.AUTO_RESPOND,
        },
    })


@app.route("/api/connections", methods=["GET"])
def get_connections():
    """获取连接列表"""
    if server is None:
        return jsonify({"success": True, "data": []})
    return jsonify({
        "success": True,
        "data": server.get_connection_list(),
    })


@app.route("/api/logs", methods=["GET"])
def get_logs():
    """获取报文日志（HTTP轮询，用于初始加载和降级）"""
    with _packet_logs_lock:
        data = list(_packet_logs[:100])
    return jsonify({"success": True, "data": data})


@app.route("/api/logs/clear", methods=["POST"])
def clear_logs():
    """清空报文日志"""
    global _packet_logs
    with _packet_logs_lock:
        _packet_logs = []
    return jsonify({"success": True, "message": "日志已清空"})


# ==================== API - 推送控制 ====================

@app.route("/api/push", methods=["POST"])
def manual_push():
    """手动触发一次数据推送"""
    try:
        data = request.get_json() or {}
        cn = data.get("cn", "2011")
    except Exception:
        cn = "2011"

    if server is None:
        return jsonify({"success": False, "message": "服务未启动"}), 500

    server.push_data_now(cn)
    return jsonify({
        "success": True,
        "message": f"已推送 CN={cn} 数据",
    })


@app.route("/api/push/realtime", methods=["POST"])
def toggle_push_realtime():
    """切换实时推送开关"""
    data = request.get_json() or {}
    enabled = data.get("enabled", True)
    data_manager.push_realtime_enabled = enabled
    return jsonify({"success": True, "enabled": enabled})


# ==================== API - 参数设置 ====================

@app.route("/api/config", methods=["PUT"])
def update_config():
    """更新运行配置并持久化"""
    try:
        data = request.get_json()
        device_updates = {}
        if "mn" in data:
            config.MN = str(data["mn"])
            device_updates["MN"] = config.MN
        if "st" in data:
            config.ST = str(data["st"])
            device_updates["ST"] = config.ST
        if "pw" in data:
            config.PW = str(data["pw"])
            device_updates["PW"] = config.PW
        if device_updates:
            save_state(device=device_updates)
        return jsonify({"success": True, "message": "配置已更新并持久化"})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 400


def start_web_console(dm: DataManager, srv: HJ212Server):
    """启动Web管理控制台"""
    global data_manager, server
    data_manager = dm
    server = srv

    # 绑定报文接收和发送回调
    srv.set_packet_callback(on_packet_received, on_packet_sent)

    logger.info(f"Web管理控制台已启动 -> http://0.0.0.0:{config.WEB_PORT}")

    app.run(
        host="0.0.0.0",
        port=config.WEB_PORT,
        debug=False,
        use_reloader=False,
        threaded=True,
    )
