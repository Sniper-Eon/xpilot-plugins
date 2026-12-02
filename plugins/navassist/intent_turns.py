"""Turn-signal facade and navigation wire adaptation; unchanged state machine."""
from __future__ import annotations
from types import SimpleNamespace as N
from .coordinator import NavTurnSignalCoordinator
from .intent_types import NavTurnPlan

def camel(name):
  first, *rest = str(name).split('_')
  return first+''.join(p[:1].upper()+p[1:] for p in rest)


def navigation(nav):
  items = nav.get('lanes') or []
  count = nav.get('laneTotalCount', -1)
  if type(count) is not int or not 1 <= count <= 16:
    count = max((int(l.get('index', -1))+1 for l in items), default=0)
  if not items:
    count = 0
  by_index = {int(l['index']): l for l in items if type(l.get('index')) is int}
  return N(valid=bool(nav.get('valid')), stale=bool(nav.get('stale', False)),
           sessionId=str(nav.get('sessionId', '')), routeRevision=int(nav.get('routeRevision', 0)),
           maneuverEventId=int(nav.get('maneuverEventId', 0)), maneuver=camel(nav.get('maneuver', 'none')),
           maneuverDistanceM=float(nav.get('distanceM', 0)),
           lanes=[N(index=i, recommended=by_index.get(i, {}).get('recommended') is True) for i in range(count)])


def payload(intent, nav):
  return dict(valid=bool(nav.get('linked', nav.get('valid'))), sessionId=str(nav.get('sessionId', '')),
              routeRevision=int(nav.get('routeRevision', 0)), maneuverEventId=int(nav.get('maneuverEventId', 0)),
              signalRequested=intent.signal_requested, direction=intent.direction.name,
              targetLaneIndex=intent.target_lane_index, spLaneChangeReady=intent.lane_change_ready,
              laneChangeAllowed=intent.lane_change_ready, reason=intent.reason, requestId=intent.request_id,
              forkNow=False, allowUnknownCrossing=False, ignoreSolidBoundary=False,
              signalPurpose='nativeLaneChange' if nav.get('maneuver') in ('slight_left', 'slight_right', 'keep_left', 'keep_right')
                and intent.target_lane_index < 0 else 'lanePreparation' if nav.get('maneuver') in
                ('merge_left', 'merge_right', 'exit_left', 'exit_right', 'ramp_left', 'ramp_right')
                or intent.target_lane_index >= 0 else 'junction')


class TurnSignalCoordinator:
  def __init__(self):
    self.core = NavTurnSignalCoordinator()
    self._synth_key = None
    self._synth_id = 0
    self._synth_last_distance = None
    self._yield_until_ns = 0
    self._lamp_seen_key = None
    self._lamp_off_since_ns = 0
    self._lamp_drops = 0
    self._real_event = None   # TURN_EV_STICKY：(session, maneuver, event_id, distance, now_ns)
    self._lc_lamp_key = None  # JUNCTION_NO_LC：已在 50 米外亮起的并道类提示灯（允许继续，不算新发起）

  def reset(self):
    self.core = NavTurnSignalCoordinator()
    self._yield_until_ns = 0
    self._lamp_seen_key = None
    self._lamp_off_since_ns = 0
    self._lamp_drops = 0

  def update(self, nav, *, speed_mps, now_ns, lookahead_time_s=8., lookahead_distance_m=None,
             turn_geometry_active=False, left_blinker=False, right_blinker=False):
    n = navigation(nav)
    # An explicit source withdrawal is final, including the turn-only path.
    # Legacy callers without linked retain their route-active compatibility path.
    armed = bool(nav.get('linked', nav.get('valid', False) or nav.get('routeActive', False))
                 and not nav.get('stale', False))
    if nav.get('linked') is False:
      # Do not let the core's temporary callback-gap grace revive a revoked source.
      self.reset()
      self._real_event = None
      self._synth_key = self._synth_last_distance = self._lc_lamp_key = None
    event_id = int(n.maneuverEventId)
    # TURN_EV_STICKY：高德 API 版同一个路口的事件号会在真实号和 0 之间来回跳（日志 21:18:37–21:19:12 右转，
    # 3585↔0 跳了 4 次，每次都被当成新提示重新打灯）。同一路线、同一机动、距离连续时沿用上一个真实事件号。
    if event_id:
      self._real_event = (n.sessionId, n.maneuver, event_id, n.maneuverDistanceM, now_ns)
    elif self._real_event is not None:
      _s, _m, _e, _d, _t = self._real_event
      if (_s == n.sessionId and _m == n.maneuver and now_ns - _t <= 30_000_000_000
          and abs(n.maneuverDistanceM - _d) <= 60.0):
        event_id = _e
        n = type(n)(**{**n.__dict__, 'maneuverEventId': _e})
    # 路口换段时手机常把当前机动报成 none（ev=0），此时用下一步机动兜底，
    # 否则转弯那一刻灯反而不亮。
    if armed and n.maneuver in ("", "none", "unknown"):
      _next = str(nav.get('nextManeuver', 'none'))
      try:
        _next_d = float(nav.get('nextDistanceM') or 0.0)
      except (TypeError, ValueError):
        _next_d = 0.0
      if _next not in ("", "none", "destination", "unknown") and 0.0 < _next_d <= 200.0:
        n = type(n)(**{**n.__dict__, 'maneuver': _next, 'maneuverDistanceM': _next_d})
    if event_id == 0 and armed and n.maneuver not in ("", "none", "destination", "unknown") and n.maneuverDistanceM > 0:
      key = (n.sessionId, n.routeRevision, n.maneuver)
      passed = (self._synth_last_distance is not None and self._synth_last_distance < 30.0
                and n.maneuverDistanceM > 100.0)
      if key != self._synth_key or passed:
        self._synth_key = key
        self._synth_id += 1
      event_id = self._synth_id
    if event_id:
      self._synth_last_distance = n.maneuverDistanceM
    plan = NavTurnPlan(armed, n.sessionId, n.routeRevision, event_id, n.maneuver, n.maneuverDistanceM)
    out = payload(self.core.update(plan, speed_mps=speed_mps, now_ns=now_ns,
                                  lookahead_time_s=lookahead_time_s,
                                  lookahead_distance_m=lookahead_distance_m,
                                  turn_geometry_active=turn_geometry_active), nav)
    key = (n.sessionId, n.routeRevision, n.maneuverEventId)
    ours = 'right' if out.get('direction') == 'RIGHT' else 'left' if out.get('direction') == 'LEFT' else ''
    opposing = bool(ours and ((ours == 'right' and left_blinker) or (ours == 'left' and right_blinker)))
    if opposing:
      # The driver used the stalk against navigation: hand the lamp over, then take the route back.
      self.core.reset()
      self._lamp_seen_key = None
      self._lamp_off_since_ns = 0
      self._lamp_drops = 0
      self._yield_until_ns = now_ns + 1_500_000_000
      return dict(out, signalRequested=False, direction='none', reason='driverYielding')
    if now_ns < self._yield_until_ns and (left_blinker or right_blinker):
      return dict(out, signalRequested=False, direction='none', reason='driverYielding')
    if not out['signalRequested']:
      self._lamp_seen_key = None
      self._lamp_off_since_ns = 0
      self._lamp_drops = 0
      return out
    lamp_on = (right_blinker if ours == 'right' else left_blinker) if ours else False
    if lamp_on:
      if self._lamp_seen_key == key and self._lamp_off_since_ns:
        self._lamp_drops += 1  # the car handed the lamp back while we still asked for it
      self._lamp_seen_key = key
      self._lamp_off_since_ns = 0
      if self._lamp_drops >= 2:
        self.core.reset()
        self._lamp_seen_key = None
        self._lamp_off_since_ns = 0
        self._lamp_drops = 0
        return dict(out, signalRequested=False, direction='none', reason='lampRejected')
    elif self._lamp_seen_key == key and not left_blinker and not right_blinker:
      if self._lamp_off_since_ns == 0:
        self._lamp_off_since_ns = now_ns
      elif now_ns - self._lamp_off_since_ns > 400_000_000:
        self.core.reset()
        self._lamp_seen_key = None
        self._lamp_off_since_ns = 0
        return dict(out, signalRequested=False, direction='none', reason='driverCancelled')
    return out

