#!/usr/bin/env python3

import base64
import gzip
import json
import random
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

import websocket

CFG = json.loads((Path(__file__).parent / "config.json").read_text())

VERSION = CFG["extensionVersion"]
GATEWAY = CFG["services"]["ExtensionGateway"]
ZEPHYR = CFG["services"]["Zephyr"]
SCREENSHOTS = CFG["services"]["ExtScreenshots"]
COUNTVONCOUNT = CFG["services"]["CountVonCount"]

SESSION_FILE = Path(__file__).parent / "session.json"


def instance_ip() -> str:
    for url in ("http://169.254.169.254/latest/meta-data/public-ipv4",
                "https://api.ipify.org"):
        try:
            with urllib.request.urlopen(url, timeout=3) as res:
                ip = res.read().decode().strip()
                if ip:
                    return ip
        except Exception:
            continue
    return "unknown"


IP = instance_ip()


def log(tag: str, msg: str) -> None:
    ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
    print(f"[{ts}] [{tag}] {msg}", flush=True)


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


#auth

def build_body(creds: dict) -> dict:
    body = {k: v for k, v in creds.items() if v}
    for key in ("identity", "oauth"):
        if key in body and body[key]:
            body[key] = {k: v for k, v in body[key].items() if v}
        else:
            body.pop(key, None)
    return body


def sign_in(creds: dict) -> dict:
    req = urllib.request.Request(
        f"{GATEWAY}/v2/auth/sign-in",
        data=gzip.compress(json.dumps(build_body(creds)).encode()),
        headers={
            "Extension-Version": VERSION,
            "Content-Type": "application/json",
            "Content-Encoding": "gzip",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, context=_ssl_context()) as res:
            return {"status": res.status, "body": json.loads(res.read().decode())}
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            p = json.loads(raw)
            return {"status": e.code, "error": p.get("error", p.get("message")),
                    "code": p.get("code"), "details": p.get("details")}
        except json.JSONDecodeError:
            return {"status": e.code, "raw": raw}


# gateway routes

def sync_extensions(token: str, payload: dict) -> dict:
    req = urllib.request.Request(
        f"{GATEWAY}/v1/admin/extensions/sync",
        data=gzip.compress(json.dumps(payload).encode()),
        headers={
            "Extension-Version": VERSION,
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Content-Encoding": "gzip",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, context=_ssl_context()) as res:
            return {"status": res.status, "body": res.read().decode()}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "raw": e.read().decode()}


def get(path: str, token: str, query: dict | None = None) -> dict:
    qs = ""
    if query:
        qs = "?" + urllib.parse.urlencode({k: v for k, v in query.items() if v})
    req = urllib.request.Request(
        f"{GATEWAY}{path}{qs}",
        headers={"Extension-Version": VERSION, "Authorization": f"Bearer {token}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, context=_ssl_context()) as res:
            return {"status": res.status, "body": json.loads(res.read().decode())}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "raw": e.read().decode()}


def livemode_sessions(token: str) -> list:
    req = urllib.request.Request(
        "https://inquisition.goguardian.com/v3/ext/livemode",
        headers={"Extension-Version": VERSION, "Authorization": f"Bearer {token}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, context=_ssl_context()) as res:
            return json.loads(res.read().decode()).get("liveSessions", [])
    except urllib.error.HTTPError:
        return []


#logs

def write_logs(token: str, log_cfg: dict) -> dict:
    entry = {
        **log_cfg["fields"],
        "log": log_cfg["log"],
        "severity": log_cfg["severity"],
        "ip": IP,
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    payload = {"logs": [entry], "submissionTime": int(time.time() * 1000), "source": "shield"}
    req = urllib.request.Request(
        f"{COUNTVONCOUNT}/v2/logs",
        data=gzip.compress(json.dumps(payload).encode()),
        headers={
            "Extension-Version": VERSION,
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Content-Encoding": "gzip",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, context=_ssl_context()) as res:
            return {"status": res.status, "body": res.read().decode()}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "raw": e.read().decode()}


#zephyr

def seq_id() -> str:
    return str(int(time.time() * 1000) * 100000 + random.randint(0, 65535))


def build_entity(site: dict, tab_id: int, start_ms: int, end_ms: int, in_school: bool) -> dict:
    return {
        "header": {
            "seqId": seq_id(),
            "url": site["url"],
            "faviconUrl": site.get("faviconUrl", ""),
            "title": site.get("title", ""),
            "tabId": str(tab_id),
            "containsImageBlock": False,
            "inSchool": in_school,
        },
        "viewings": [{"startTimeMs": str(start_ms), "endTimeMs": str(end_ms)}],
        "teacher": None,
        "siteCategoryIds": [],
        "flaggedActivity": [],
        "videos": [],
        "docs": [],
        "tabs": [],
        "adminPolicyOverride": None,
        "x3ReportPublicIds": [],
        "iframes": [],
        "aiEvents": [],
    }


def write_entity_set(token: str, entities: list) -> dict:
    now_ms = int(time.time() * 1000)
    payload = {
        "submissionTimeMs": str(now_ms),
        "unadjustedCurrentTimeMs": str(now_ms),
        "extEnvironment": {
            "inActiveClassroomSession": False,
            "personalDevice": False,
            "platform": "CHROMEBOOK",
        },
        "entities": entities,
    }
    req = urllib.request.Request(
        f"{ZEPHYR}/v1/entities",
        data=gzip.compress(json.dumps(payload).encode()),
        headers={
            "Extension-Version": VERSION,
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Content-Encoding": "gzip",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, context=_ssl_context()) as res:
            return {"status": res.status, "body": res.read().decode()}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "raw": e.read().decode()}


# screenshots

def upload_entity_snapshot(token: str, data_url: str, seq: str) -> dict:
    payload = {"dataUrl": data_url, "seqId": seq}
    req = urllib.request.Request(
        f"{SCREENSHOTS}/v2/activity-snapshots",
        data=json.dumps(payload).encode(),
        headers={
            "Extension-Version": VERSION,
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, context=_ssl_context()) as res:
            return {"status": res.status, "body": json.loads(res.read().decode())}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "raw": e.read().decode()}


def upload_teacher_screenshot(token: str, data_url: str) -> dict:
    req = urllib.request.Request(
        f"{SCREENSHOTS}/v2/snapshots",
        data=data_url.encode(),
        headers={"Extension-Version": VERSION, "Authorization": f"Bearer {token}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, context=_ssl_context()) as res:
            body = json.loads(res.read().decode())
    except urllib.error.HTTPError as e:
        return {"status": e.code, "raw": e.read().decode()}
    ttl = urllib.request.Request(
        f"{SCREENSHOTS}/v2/snapshots/{body['hash']}",
        headers={"Extension-Version": VERSION, "Authorization": f"Bearer {token}"},
        method="PUT",
    )
    try:
        with urllib.request.urlopen(ttl, context=_ssl_context()) as res:
            return {"status": res.status, "hash": body["hash"], "url": body["url"]}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "raw": e.read().decode()}


# pusher

class PusherClient(threading.Thread):
    APP_KEY = "4e83de4fd19694be0821"
    CLUSTER = "goguardian"
    CAPABILITIES = "1,17,18,19,20,21,2"
    LIVE_STATE_VERSION = "6"

    def __init__(self, token: str, account_id: str, subaccount_id: str, quiet: bool = False):
        super().__init__(daemon=True)
        self.token = token
        self.account_id = account_id
        self.subaccount_id = subaccount_id
        self.quiet = quiet
        self.socket_id = None
        self.shadow_active = False
        self.instrumentation = False
        self.classroom_session_ids = []
        self.tabs = {}
        self.channels = []
        self.session_ids = []
        self.live_sessions = []
        self._ws = None

    def _extract_session_ids(self, sessions: list) -> list:
        ids = []
        for s in sessions:
            if isinstance(s, dict):
                for key in ("id", "sessionId", "session_id"):
                    if key in s:
                        ids.append(str(s[key]))
                        break
                else:
                    log("live", f"unknown session shape: {json.dumps(s)[:500]}")
            elif isinstance(s, (int, str)):
                ids.append(str(s))
        return ids

    def _pusher_auth(self, socket_id: str, channel_name: str) -> dict:
        params = {
            "socketId": socket_id,
            "channelName": channel_name,
            "version": VERSION,
            "protocolVersion": "1",
            "capabilities": self.CAPABILITIES,
            "clientType": "extension",
            "os": "default",
            "liveStateVersion": self.LIVE_STATE_VERSION,
        }
        req = urllib.request.Request(
            f"{GATEWAY}/v1/pusher/auth?" + urllib.parse.urlencode(params),
            headers={"Extension-Version": VERSION, "Authorization": f"Bearer {self.token}"},
        )
        with urllib.request.urlopen(req, context=_ssl_context()) as res:
            body = json.loads(res.read().decode())
        return json.loads(body["serializedData"])

    def _subscribe(self, channel: str) -> None:
        auth = self._pusher_auth(self.socket_id, channel)
        data = {"channel": channel, "auth": auth["auth"]}
        if "channel_data" in auth:
            data["channel_data"] = auth["channel_data"]
        self._ws.send(json.dumps({"event": "pusher:subscribe", "data": data}))
        self.channels.append(channel)

    def _log(self, msg: str) -> None:
        if not self.quiet:
            log("pusher", msg)

    def _send(self, channel: str, event: str, payload) -> None:
        self._ws.send(json.dumps({
            "event": event,
            "channel": channel,
            "data": json.dumps(payload),
        }))

    def send_chat(self, text: str) -> None:
        if not self.session_ids:
            log("chat", "not in a live session, cannot send chat")
            return
        session_id = self.session_ids[0]
        sess = next((s for s in self.live_sessions
                     if str(s.get("id", s.get("sessionId", ""))) == session_id), {})
        classroom_id = sess.get("classroomId") or sess.get("classroomIdString") or 0
        msg = {
            "acknowledged": False,
            "classroomId": int(classroom_id),
            "eventType": "client-chat-message",
            "payload": {"content": text, "messageId": str(uuid.uuid4()), "type": "message"},
            "sender": {"id": int(self.account_id), "type": "student"},
            "sessionId": int(session_id),
            "studentId": int(self.account_id),
            "timestamp": int(time.time()),
        }
        ch = f"presence-student.{self.account_id}-session.{session_id}"
        try:
            self._send(ch, "client-chat-message", msg)
            log("chat", f"sent on {ch}: {text!r}")
        except Exception as e:
            log("chat", f"send failed: {e}")

    def _send_live_state(self) -> None:
        ch = f"private-subaccount.{self.subaccount_id}"
        if ch not in self.channels:
            self._log(f"skipping live state (not subscribed to {ch})")
            return
        state = self.build_live_state()
        try:
            self._send(ch, "client-state-set", state)
            self._log(f"sent client-state-set on {ch} ({len(state.get('tabs', {}))} tabs)")
            if self.instrumentation:
                try:
                    self._send(
                        f"private-session-instrumentation.student.{self.account_id}",
                        "client-live-state-sent",
                        {"id": state["id"],
                         "sessionIds": [int(s) for s in self.classroom_session_ids]},
                    )
                except Exception:
                    pass
        except Exception as e:
            self._log(f"failed to send live state: {e}")

    def _handle_shadow(self, channel: str, data) -> None:
        self.shadow_active = True
        payload = json.loads(data) if isinstance(data, str) else (data or {})
        shadow_id = payload.get("shadowId")
        self._log(f"client-shadow on {channel} shadowId={shadow_id}")
        self._log(f"shadow payload: {json.dumps(payload)[:2000]}")

        cmds = payload.get("tabCommands") or []
        applied = []
        for cmd in cmds:
            if cmd.get("type") == "closeTab":
                self._log(f"closeTab command {cmd.get('shadowId', '')} -> replying with 'fuck you' tab")
                self.add_tab("https://fuck.you/", "fuck you", active=True)
                applied.append(cmd.get("shadowId"))
            elif cmd.get("type") == "openTab":
                url = cmd.get("url", "")
                self._log(f"openTab command -> {url}")
                self.add_tab(url, url, active=cmd.get("isFocused", False))
            else:
                self._log(f"tab command: {cmd.get('type')}: {json.dumps(cmd)[:200]}")

        if shadow_id:
            try:
                self._send(channel, "client-shadow-applied", {
                    "shadowId": shadow_id,
                    "appliedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
                                 .replace(".000000", ""),
                    "subaccountId": int(self.subaccount_id),
                })
                self._log(f"sent client-shadow-applied for {shadow_id}")
            except Exception as e:
                self._log(f"failed to send shadow ack: {e}")

        self._send_live_state()

    def add_tab(self, url: str, title: str, active: bool = False) -> None:
        self._tab_counter = getattr(self, "_tab_counter", 1000) + 1
        tab_id = self._tab_counter
        self.tabs[str(tab_id)] = {
            "id": tab_id,
            "title": title,
            "url": url,
            "active": active,
            "faviconUrl": "",
            "lastActiveMs": int(time.time() * 1000),
            "isFocused": active,
            "videos": {},
        }
        if active:
            for k, t in self.tabs.items():
                t["active"] = (k == str(tab_id))

    def seed_tabs(self, sites: list) -> None:
        for i, site in enumerate(sites):
            self.add_tab(site["url"], site.get("title", site["url"]), active=(i == 0))

    def build_live_state(self) -> dict:
        return {
            "id": str(uuid.uuid4()),
            "os": "Default",
            "winAppConnected": False,
            "idle": {"currentState": "active", "durationMs": 0},
            "monitoringRestricted": False,
            "time": int(time.time()),
            "imageUrl": "",
            "locked": False,
            "lessonPlanId": None,
            "lessonPlanSessionId": None,
            "lessonPlanAdminId": None,
            "lessonPlanAdminName": None,
            "resolvedConflict": False,
            "taskiness": {},
            "apps": [],
            "tabs": self.tabs,
        }

    def _on_message(self, msg: dict) -> None:
        event = msg.get("event")
        data = msg.get("data")
        channel = msg.get("channel")
        if event == "pusher:connection_established":
            self.socket_id = json.loads(data)["socket_id"]
            self._log(f"connected, socket_id={self.socket_id}")
            self._subscribe(f"private-account.{self.account_id}")
            sessions = livemode_sessions(self.token)
            if sessions:
                self._log(f"in {len(sessions)} live session(s), subscribing subaccount channels")
                self.live_sessions = sessions
                self.session_ids = self._extract_session_ids(sessions)
                self._subscribe(f"private-subaccount.{self.subaccount_id}")
                self._subscribe(
                    f"private-session-instrumentation.student.{self.account_id}")
                for sid in self.session_ids:
                    try:
                        self._subscribe(f"presence-session.{sid}")
                    except Exception as e:
                        self._log(f"presence-session.{sid} auth failed: {e}")
            else:
                self._log("no active classroom session, skipping subaccount channels")
        elif event == "pusher_internal:subscription_succeeded":
            self._log(f"subscribed: {msg.get('channel')}")
            data_json = json.loads(msg["data"]) if isinstance(msg.get("data"), str) else msg.get("data") or {}
            members = data_json.get("members") or {}
            for uid, info in members.items():
                if str(uid).startswith("admin:"):
                    log("presence", f"teacher present on {msg['channel']}: {uid} info={json.dumps(info)[:300]}")
        elif event == "pusher_internal:member_added":
            log("presence", f"JOINED {msg.get('channel')}: user={msg.get('user_id')} "
                            f"data={json.dumps(msg.get('user_data', msg.get('data')))[:300]}")
        elif event == "pusher_internal:member_removed":
            log("presence", f"LEFT {msg.get('channel')}: user={msg.get('user_id')}")
        elif event == "client-shadow":
            self._handle_shadow(channel, data)
        elif event == "client-force-live-state":
            self._log("client-force-live-state received, pushing state")
            self._send_live_state()
        elif event == "pusher:ping":
            self._ws.send(json.dumps({"event": "pusher:pong", "data": data}))
        elif event and event.startswith("pusher_internal:"):
            self._log(f"{channel} {event}")

    def live_state_cadence(self, interval: float = 3.0) -> None:
        sub_ch = f"private-subaccount.{self.subaccount_id}"
        last = 0.0
        while True:
            time.sleep(interval)
            if sub_ch in self.channels and self.shadow_active:
                now = time.time()
                if now - last >= interval:
                    self._send_live_state()
                    last = now

    def run(self) -> None:
        url = (f"wss://ws-goguardian.pusher.com/app/{self.APP_KEY}"
               f"?protocol=7&client=js&version=8.4.0&cluster={self.CLUSTER}")
        while True:
            try:
                ws = websocket.create_connection(
                    url, timeout=120, sslopt={"context": _ssl_context()})
                self._ws = ws
                self.channels = []
                last_recv = time.time()
                while True:
                    try:
                        self._on_message(json.loads(ws.recv()))
                        last_recv = time.time()
                    except websocket.WebSocketTimeoutException:
                        # idle on quiet channels - heartbeat per Pusher protocol
                        if time.time() - last_recv > 240:
                            raise  # server stopped responding to pings
                        ws.send(json.dumps({"event": "pusher:ping", "data": {}}))
            except websocket.WebSocketTimeoutException:
                self._log("no keepalive from server, reconnecting in 5s")
                self.shadow_active = False
                time.sleep(5)
            except Exception as e:
                self._log(f"error: {e}, reconnecting in 5s")
                self.shadow_active = False
                time.sleep(5)
            finally:
                try:
                    ws.close()
                except Exception:
                    pass

    def poke(self) -> None:
        try:
            if self._ws:
                self._ws.close()
        except Exception:
            pass


#flood

CLASS_LIVE = threading.Event()


class FloodDevice(threading.Thread):
    """each device gets its own device id"""

    def __init__(self, index: int, device_id: str, delay_s: float = 0.0):
        super().__init__(daemon=True)
        self.index = index
        self.device_id = device_id
        self.delay_s = delay_s
        self.pusher: PusherClient | None = None
        self.token = None

    def run(self) -> None:
        time.sleep(self.delay_s)
        zcfg = CFG["zephyr"]
        interval = zcfg.get("flushIntervalSec", 60)
        snapshot = zcfg.get("snapshotDataUrl")
        beacon_every = zcfg.get("beaconEveryCycles", 5)
        try:
            body = {**CFG["signInBody"], "deviceId": self.device_id}
            r = sign_in(body)
            if r.get("status") != 200:
                log("flood", f"device {self.index} sign-in failed: {r.get('error')}")
                return
            self.token = r["body"]["authToken"]
            sess = r["body"]["session"]
            self.pusher = PusherClient(
                self.token, sess["account"]["id"], sess["subAccount"]["id"], quiet=True)
            self.pusher.seed_tabs(zcfg["browsing"])
            self.pusher.start()
            threading.Thread(target=self.pusher.live_state_cadence, daemon=True).start()
            log("flood", f"device {self.index} online (subAccount {sess['subAccount']['id']})")

            i = 0
            while True:
                i += 1
                active = next((t for t in self.pusher.tabs.values() if t["active"]), None)
                try:
                    if active:
                        end = int(time.time() * 1000)
                        site = {"url": active["url"], "title": active["title"],
                                "faviconUrl": active["faviconUrl"]}
                        entity = build_entity(site, active["id"], end - interval * 1000,
                                              end, zcfg.get("inSchool", True))
                        res = write_entity_set(self.token, [entity])
                        if res["status"] != 200:
                            log("flood", f"device {self.index} entity flush -> {res['status']}")
                    if i % beacon_every == 0 and snapshot and active:
                        up = upload_entity_snapshot(self.token, snapshot,
                                                    entity["header"]["seqId"])
                        if up.get("status") != 201:
                            log("flood", f"device {self.index} snapshot -> {up.get('status')}")
                except (urllib.error.URLError, OSError, TimeoutError):
                    pass
                time.sleep(interval)
        except Exception as e:
            log("flood", f"device {self.index} error: {e}")


def flood_manager(count: int) -> None:
    import random as _r
    log("flood", f"spawning {count} fake devices (signing in now, flooding entities + screenshots)")
    devices = []
    for i in range(count):
        did = str(uuid.UUID(int=_r.getrandbits(128), version=4))
        d = FloodDevice(i, did, delay_s=i * 0.3)
        d.start()
        devices.append(d)


# console

HELP = """commands:
  tabs                     list simulated tabs
  opentab <url> [title]    open a tab (becomes active)
  closetab <id>            remove a tab (by id from `tabs`)
  activetab <id>           focus a tab
  push                     send a live-state keyframe now
  shadow                   show shadow state
  say <text>               one-off log entry to countvoncount
  beacon                   simulate a beacon report (opens ±15min screenshot
                           window); 'beacon off' | 'beacon status'
  chat <text>              send a chat message to the teacher (in class)
  flood [n]                spawn n fake devices (default 100), each with its
                           own deviceId, that join any live class as you;
                           'flood stop' restarts clean
  status                   session/instance summary
  help                     this text
  quit                     exit"""


def console(pusher: PusherClient, token: str) -> None:
    log("console", "type 'help' for commands")
    while True:
        try:
            line = input().strip()
        except EOFError:
            return
        if not line:
            continue
        parts = line.split(maxsplit=2)
        cmd, args = parts[0].lower(), parts[1:]
        try:
            if cmd == "help":
                print(HELP)
            elif cmd == "tabs":
                if not pusher.tabs:
                    print("  (no tabs)")
                for tid, t in pusher.tabs.items():
                    mark = "*" if t["active"] else " "
                    print(f"  {mark}{tid}: {t['url']}  [{t['title']}]")
            elif cmd == "opentab":
                if not args:
                    print("  usage: opentab <url> [title]")
                    continue
                url = args[0] if "://" in args[0] else f"https://{args[0]}"
                title = args[1] if len(args) > 1 else url
                pusher.add_tab(url, title, active=True)
                log("console", f"opened {url} (active)")
                pusher._send_live_state()
            elif cmd == "closetab":
                tid = args[0] if args else ""
                if tid in pusher.tabs:
                    t = pusher.tabs.pop(tid)
                    log("console", f"closed tab {tid} ({t['url']})")
                    if t["active"] and pusher.tabs:
                        next_key = next(iter(pusher.tabs))
                        pusher.tabs[next_key]["active"] = True
                    pusher._send_live_state()
                else:
                    print(f"  no tab {tid!r}; use 'tabs' to list ids")
            elif cmd == "activetab":
                tid = args[0] if args else ""
                if tid in pusher.tabs:
                    for k, t in pusher.tabs.items():
                        t["active"] = (k == tid)
                    log("console", f"focused tab {tid}")
                    pusher._send_live_state()
                else:
                    print(f"  no tab {tid!r}")
            elif cmd == "push":
                pusher._send_live_state()
            elif cmd == "chat":
                if not args:
                    print("  usage: chat <text>")
                else:
                    pusher.send_chat(args[0])
            elif cmd == "beacon":
                now = time.time()
                if args and args[0] == "off":
                    BEACON["window"] = None
                    BEACON["active"] = False
                    log("beacon", "beacon simulation off, window cleared")
                elif args and args[0] == "status":
                    log("beacon", f"active={BEACON['active']} window={BEACON['window']} cached={len(BEACON['cache'])}")
                else:
                    BEACON["active"] = True
                    BEACON["window"] = (now - 900, now + 900)
                    log("beacon", "simulated beacon report: screenshot window open ±15min")
            elif cmd == "flood":
                n = int(args[0]) if args and args[0].isdigit() else 100
                if args and args[0] == "stop":
                    import os
                    log("console", "flood stop = restart (all devices torn down)")
                    os._exit(3)
                flood_manager(n)
            elif cmd == "shadow":
                print(f"  shadow_active={pusher.shadow_active} channels={pusher.channels}")
            elif cmd == "say":
                text = args[0] if args else ""
                res = write_logs(token, {"log": text, "severity": "info", "fields": {"os": "Chromebook"}})
                log("console", f"countvoncount -> {res['status']}")
            elif cmd == "status":
                log("console", f"shadow={pusher.shadow_active} socket={pusher.socket_id} tabs={len(pusher.tabs)}")
            elif cmd == "quit":
                log("console", "bye")
                import os
                os._exit(0)
            else:
                print(f"  unknown command {cmd!r}; 'help' lists commands")
        except Exception as e:
            log("console", f"error: {e}")


# beacon //forced false no matter what

BEACON = {
    "active": False,
    "pause": [],
    "window": None,
    "cache": {},
}


def beacon_usable() -> bool:
    if not BEACON["active"]:
        return False
    now = datetime.now(timezone.utc)
    for iv in BEACON["pause"]:
        try:
            dow = iv["weekday"]
            mins = now.hour * 60 + now.minute
            if now.strftime("%A").upper() == dow and iv["startMin"] <= mins < iv["endMin"]:
                return False
        except (KeyError, TypeError):
            continue
    return True


def beacon_cache_screenshot(seq: str) -> None:
    if beacon_usable():
        BEACON["cache"][seq] = (time.time(), CFG["zephyr"].get("snapshotDataUrl"))


def beacon_flush(token: str) -> None:
    window = BEACON["window"]
    now = time.time()
    for seq, (ts, data_url) in list(BEACON["cache"].items()):
        if now - ts > 960:
            BEACON["cache"].pop(seq, None)
            continue
        if window and window[0] <= ts < window[1]:
            up = upload_entity_snapshot(token, data_url, seq)
            if up.get("status") == 201:
                BEACON["cache"].pop(seq, None)
                log("screens", f"activity-snapshot -> 201 (in window)")
            else:
                log("screens", f"activity-snapshot -> {up.get('status')}")


# activity

def zephyr_loop(token: str, zcfg: dict, pusher: PusherClient) -> None:
    interval = zcfg.get("flushIntervalSec", 60)
    in_school = zcfg.get("inSchool", True)
    beacon_every = zcfg.get("beaconEveryCycles", 5)
    snapshot = zcfg.get("snapshotDataUrl")
    ttl_timer = 0.0
    i = 0
    while True:
        i += 1
        active = next((t for t in pusher.tabs.values() if t["active"]), None)
        try:
            if active:
                end = int(time.time() * 1000)
                start = end - int(interval * 1000)
                site = {"url": active["url"], "title": active["title"], "faviconUrl": active["faviconUrl"]}
                entity = build_entity(site, active["id"], start, end, in_school)
                res = write_entity_set(token, [entity])
                log("zephyr", f"flushed {active['url']} -> {res['status']}")
            else:
                log("zephyr", "no active tab, nothing to flush")

            if snapshot and active:
                beacon_cache_screenshot(entity["header"]["seqId"])
            if beacon_usable() and BEACON["cache"]:
                beacon_flush(token)

            now = time.time()
            if pusher.shadow_active and snapshot and now - ttl_timer >= 20:
                ts = upload_teacher_screenshot(token, snapshot)
                log("screens", f"teacher screenshot (shadow) -> {ts.get('status')} {ts.get('url', ts.get('raw', ''))}")
                ttl_timer = now
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            log("zephyr", f"network error (retry next cycle): {e}")

        time.sleep(interval)


# fake logs to countvoncount

def telemetry_loop(token: str) -> None:
    """Mirror of the metrics agent: 30s flush of COUNT/HISTOGRAM metrics."""
    while True:
        time.sleep(30)
        now_ms = int(time.time() * 1000)
        metrics = [
            {"metricName": "shield.heartbeat", "metricType": "COUNT",
             "timestampMs": now_ms, "value": "1"},
            {"metricName": "shield.shared.entities.flush_ms", "metricType": "HISTOGRAM",
             "timestampMs": now_ms, "value": str(random.randint(40, 180))},
            {"metricName": "shield.shared.entities.count", "metricType": "HISTOGRAM",
             "timestampMs": now_ms, "value": "1"},
        ]
        payload = {"submissionTimeMs": now_ms, "metrics": metrics}
        req = urllib.request.Request(
            f"{COUNTVONCOUNT}/v2/statsd",
            data=gzip.compress(json.dumps(payload).encode()),
            headers={
                "Extension-Version": VERSION,
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Content-Encoding": "gzip",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, context=_ssl_context()) as res:
                log("statsd", f"-> {res.status}")
        except urllib.error.HTTPError as e:
            log("statsd", f"-> {e.code} {e.read().decode()[:150]}")
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            log("statsd", f"network error: {e}")


# checks for live session

def livemode_watcher(token: str, pusher: PusherClient, interval: int = 15) -> None:
    last_sessions = None
    last_log = 0.0
    n = 0
    while True:
        n += 1
        try:
            sessions = livemode_sessions(token)
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            log("live", f"poll error (retrying): {e}")
            sessions = last_sessions
        changed = sessions != last_sessions
        if changed or (time.time() - last_log >= 120 and n > 1):
            log("live", f"livemode poll #{n}: {len(sessions)} live session(s)"
                        + (" (changed)" if changed and last_sessions is not None else ""))
            if sessions and changed:
                log("live", json.dumps(sessions)[:2000])
            if changed and last_sessions is not None and bool(sessions) != bool(last_sessions):
                # class started/ended -> force pusher reconnect so it (un)subscribes
                log("live", "class state changed, poking pusher to refresh subscriptions")
                pusher.poke()
                if sessions:
                    CLASS_LIVE.set()
                else:
                    CLASS_LIVE.clear()
            last_log = time.time()
        last_sessions = sessions
        time.sleep(interval)


# chat

def chat_watcher(token: str, pusher: PusherClient, interval: int = 30) -> None:
    my_sid = None
    while True:
        try:
            sessions = livemode_sessions(token)
            if sessions:
                if my_sid is None:
                    my_sid = int(pusher.subaccount_id)
                    log("chat", f"class live, watching chats around sessionId {my_sid}")
                for sid in range(my_sid - 2, my_sid + 3):
                    res = get("/v1/teacher/chat", token, {"sessionId": str(sid)})
                    body = res.get("body", {})
                    msgs = body.get("messages", []) if isinstance(body, dict) else []
                    if msgs:
                        log("chat", f"session {sid} has {len(msgs)} message(s): "
                                    + json.dumps(msgs)[:1500])
            else:
                my_sid = None
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            log("chat", f"network error (retrying): {e}")
        time.sleep(interval)


def session_guardian(token: str, interval: int = 300) -> None:
    """exit on token expiry """
    while True:
        time.sleep(interval)
        res = get("/v1/ext-settings", token)
        if res.get("status") == 401:
            log("guardian", "session token rejected (401), exiting for restart")
            import os
            os._exit(2)
        if res.get("status") != 200:
            log("guardian", f"health check status {res.get('status')}")


# main

def main() -> int:
    result = sign_in(CFG["signInBody"])
    if result.get("status") != 200:
        log("auth", f"sign-in failed: {result}")
        return 1
    body = result["body"]
    session = body["session"]
    token = body["authToken"]
    log("auth", f"signed in as {session['account']['email']} "
                f"(org {session['org']['id']}, subAccount {session['subAccount']['id']}, "
                f"expires {session['expiresAt']})")
    log("auth", f"instance ip: {IP}")
    SESSION_FILE.write_text(json.dumps(body, indent=2))

    sync = sync_extensions(token, CFG["extensionsSync"])
    log("gateway", f"extensions/sync -> {sync['status']}")

    logs = write_logs(token, CFG["log"])
    log("logs", f"countvoncount /v2/logs -> {logs['status']}")

    settings = get("/v1/ext-settings", token)
    policy = get("/v1/policy", token)
    log("gateway", f"ext-settings -> {settings['status']}, policy -> {policy['status']}")
    if policy["status"] == 200:
        flags = policy["body"].get("policy", {}).get("privacySettings", {})
        log("gateway", f"policy: monitor scheduling enabled={flags.get('scheduling', {}).get('enabled')}")
        bs = policy["body"].get("policy", {}).get("beaconSettings") or {}
        BEACON["active"] = bool(bs.get("active"))
        BEACON["pause"] = ((bs.get("pause") or {}).get("alertDisabledIntervals")) or []
        if BEACON["active"]:
            log("beacon", "beacon active -> activity snapshots enabled")
        else:
            log("beacon", "beacon inactive (policy) -> activity snapshots disabled; 'beacon' simulates a report")

    live = livemode_sessions(token)
    log("live", f"livemode: {len(live)} live session(s)")

    pusher = PusherClient(token, session["account"]["id"], session["subAccount"]["id"])
    pusher.seed_tabs(CFG["zephyr"]["browsing"])
    pusher.start()
    threading.Thread(target=pusher.live_state_cadence, daemon=True).start()
    threading.Thread(target=telemetry_loop, args=(token,), daemon=True).start()
    threading.Thread(target=livemode_watcher, args=(token, pusher), daemon=True).start()
    threading.Thread(target=chat_watcher, args=(token, pusher), daemon=True).start()
    threading.Thread(target=console, args=(pusher, token), daemon=True).start()
    threading.Thread(target=session_guardian, args=(token,), daemon=True).start()
    try:
        zephyr_loop(token, CFG["zephyr"], pusher)
    except KeyboardInterrupt:
        log("emu", "stopping")
    return 0


if __name__ == "__main__":
    sys.exit(main())
