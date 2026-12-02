"""C3 侧：接收手机广播的车端意图 + 0x5D9 子帧（UDP 4214）。

独立于导航报文，导航不开也能工作。
"""
import json
import socket
import threading
import time

PORT = 4214
_lock = threading.Lock()
_state = {'i': -1, 'at': 0.0, 'n': 0, 'd': {}, 'd_at': 0.0}
_started = [False]


def _loop():
  try:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(('0.0.0.0', PORT))
    sock.settimeout(1.0)
  except Exception:
    return
  while True:
    try:
      data, _ = sock.recvfrom(1024)
    except socket.timeout:
      continue
    except Exception:
      time.sleep(0.5)
      continue
    try:
      obj = json.loads(data.decode('utf-8', 'ignore'))
      now = time.monotonic()
      i = int(obj.get('i', -1))
      with _lock:
        if 0 <= i <= 3:
          _state['i'] = i
          _state['at'] = now
        _state['n'] += 1
        d = obj.get('d')
        if isinstance(d, str) and d:
          parsed = {}
          for part in d.split(','):
            if ':' in part:
              k, v = part.split(':', 1)
              if k.isdigit() and len(v) == 16:
                parsed[int(k)] = v
          if parsed:
            _state['d'] = parsed
            _state['d_at'] = now
    except Exception:
      continue


def start():
  if _started[0]:
    return
  _started[0] = True
  threading.Thread(target=_loop, daemon=True, name='car-intent-udp').start()


def intent(max_age_s=1.5):
  with _lock:
    if _state['i'] < 0 or time.monotonic() - _state['at'] > max_age_s:
      return -1
    return int(_state['i'])


def targets(max_age_s=3.0):
  """返回 {子帧号: 8字节hex}；过期返回空。"""
  with _lock:
    if not _state['d'] or time.monotonic() - _state['d_at'] > max_age_s:
      return {}
    return dict(_state['d'])
