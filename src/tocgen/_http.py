"""审核台和独立书库共用的 HTTP 读写边界。"""
import json


_DISCONNECTED = (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)


def read_json(handler) -> dict | None:
    """请求中断或提前 EOF 时停止处理，避免提交不完整的写请求。"""
    length = int(handler.headers.get("Content-Length", 0))
    if not 0 < length <= 524288:
        raise ValueError("JSON 请求长度非法")
    if handler.headers.get_content_type() != "application/json":
        raise ValueError("请求须使用 application/json")
    try:
        body = handler.rfile.read(length)
    except _DISCONNECTED:
        handler.close_connection = True
        return None
    if len(body) != length:
        handler.close_connection = True
        return None
    data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError("请求须为 JSON 对象")
    return data


def send_bytes(handler, status, body, content_type, *, cached=False, origin=None, headers=None):
    # end_headers 也会写 socket。只在传输层处理断连，业务异常仍走原错误映射。
    try:
        handler.send_response(status)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Cache-Control", "max-age=300" if cached else "no-store")
        handler.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (headers or {}).items():
            handler.send_header(k, v)
        if origin:
            handler.send_header("Access-Control-Allow-Origin", origin)
            handler.send_header("Vary", "Origin")
            handler.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            handler.send_header("Access-Control-Allow-Headers", "Content-Type")
        handler.end_headers()
        handler.wfile.write(body)
    except _DISCONNECTED:
        handler.close_connection = True
