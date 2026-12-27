"""由 `protocol/protocol.json` 生成，**不要手改**。

改契约：编辑 protocol/protocol.json → `python3 tools/gen_protocol.py`。

插件与网关都用这一份解析，避免"网关加了字段、插件没跟上"这种只在某条链路上才暴露的错。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

PROTOCOL_VERSION = 1

OPS = {
    "hello": "hello",
    "hello.app": "hello.app",
    "hello.ack": "hello.ack",
    "subscribe": "subscribe",
    "deliver": "deliver",
    "message": "message",
    "ack": "ack",
    "read": "read",
    "receipt": "receipt",
    "typing": "typing",
    "pull": "pull",
    "replay": "replay",
    "message.deleted": "message.deleted",
    "error": "error",
    "ping": "ping",
    "pong": "pong",
    "auth.challenge": "auth.challenge",
    "auth": "auth",
    "auth.ok": "auth.ok",
    "device.revoked": "device.revoked",
    "approval": "approval",
    "approval.resolve": "approval.resolve",
    "approval.resolved": "approval.resolved",
    "card": "card",
    "card.resolve": "card.resolve",
    "card.resolved": "card.resolved",
    "audit": "audit",
    "card.choice": "card.choice",
    "conversation.deleted": "conversation.deleted",
    "handoff.alert": "handoff.alert",
    "handoff.config": "handoff.config",
    "handoff.progress": "handoff.progress",
    "handoff.resolved": "handoff.resolved",
    "handoff.running": "handoff.running",
    "manifest": "manifest",
    "manifest.remove": "manifest.remove",
    "manifest.upsert": "manifest.upsert",
    "models": "models",
    "presence": "presence",
    "relay.closed": "relay.closed",
    "relay.data": "relay.data",
    "relay.error": "relay.error",
    "server.restarting": "server.restarting",
    "stop": "stop",
    "stop.ack": "stop.ack",
    "stream": "stream",
}


def _req(d: Dict[str, Any], key: str) -> Any:
    if key not in d or d[key] is None:
        raise ValueError(f"missing required field: {key}")
    return d[key]


def _opt_str(d: Dict[str, Any], key: str) -> Optional[str]:
    v = d.get(key)
    if v is None:
        return None
    s = str(v)
    # 与两端一致：JSON null / 空串 / 字面 "null" 都按"没有"处理
    return None if s in ("", "null") else s


def _opt_int(d: Dict[str, Any], key: str) -> Optional[int]:
    v = d.get(key)
    if v is None or v == "":
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None




@dataclass
class Attachment:
    media_id: str
    uri: str = None
    sha256: str = None
    name: str = None
    mime: str = None
    size: int = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Attachment":
        return cls(
            media_id=str(_req(d, 'media_id')),
            uri=_opt_str(d, 'uri'),
            sha256=_opt_str(d, 'sha256'),
            name=_opt_str(d, 'name'),
            mime=_opt_str(d, 'mime'),
            size=_opt_int(d, 'size'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['media_id'] = self.media_id
        out['uri'] = self.uri
        out['sha256'] = self.sha256
        out['name'] = self.name
        out['mime'] = self.mime
        out['size'] = self.size
        return out

@dataclass
class Message:
    seq: int
    node: str
    direction: str
    text: str
    at: str
    attachments: List[Attachment]
    msg_id: str = None
    profile: str = None
    kind: str = None
    media_id: str = None
    media_url: str = None
    reply_to: str = None
    deleted: bool = None
    meta: Any = None
    delivered_at: str = None
    agent_read_at: str = None
    client_at: int = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Message":
        return cls(
            seq=int(_req(d, 'seq')),
            msg_id=_opt_str(d, 'msg_id'),
            node=str(_req(d, 'node')),
            profile=_opt_str(d, 'profile'),
            direction=str(_req(d, 'direction')),
            text=str(_req(d, 'text')),
            at=str(_req(d, 'at')),
            kind=_opt_str(d, 'kind'),
            media_id=_opt_str(d, 'media_id'),
            media_url=_opt_str(d, 'media_url'),
            reply_to=_opt_str(d, 'reply_to'),
            deleted=d.get('deleted'),
            attachments=[Attachment.from_dict(x) for x in (d.get('attachments') or [])],
            meta=d.get('meta'),
            delivered_at=_opt_str(d, 'delivered_at'),
            agent_read_at=_opt_str(d, 'agent_read_at'),
            client_at=_opt_int(d, 'client_at'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['seq'] = self.seq
        out['msg_id'] = self.msg_id
        out['node'] = self.node
        out['profile'] = self.profile
        out['direction'] = self.direction
        out['text'] = self.text
        out['at'] = self.at
        out['kind'] = self.kind
        out['media_id'] = self.media_id
        out['media_url'] = self.media_url
        out['reply_to'] = self.reply_to
        out['deleted'] = self.deleted
        out['attachments'] = [x.to_dict() for x in self.attachments]
        out['meta'] = self.meta
        out['delivered_at'] = self.delivered_at
        out['agent_read_at'] = self.agent_read_at
        out['client_at'] = self.client_at
        return out

@dataclass
class Target:
    profile: str = None
    node: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Target":
        return cls(
            profile=_opt_str(d, 'profile'),
            node=_opt_str(d, 'node'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['profile'] = self.profile
        out['node'] = self.node
        return out

@dataclass
class DeltaPatch:
    base_version_code: int
    base_sha256: str
    url: str
    sha256: str
    bytes: int

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "DeltaPatch":
        return cls(
            base_version_code=int(_req(d, 'base_version_code')),
            base_sha256=str(_req(d, 'base_sha256')),
            url=str(_req(d, 'url')),
            sha256=str(_req(d, 'sha256')),
            bytes=int(_req(d, 'bytes')),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['base_version_code'] = self.base_version_code
        out['base_sha256'] = self.base_sha256
        out['url'] = self.url
        out['sha256'] = self.sha256
        out['bytes'] = self.bytes
        return out

@dataclass
class Release:
    version_name: str
    version_code: int
    url: str
    build: int = None
    url_public: str = None
    sha256: str = None
    size: int = None
    bytes: int = None
    notes: str = None
    published_at: str = None
    patch: DeltaPatch = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Release":
        return cls(
            version_name=str(_req(d, 'version_name')),
            version_code=int(_req(d, 'version_code')),
            build=_opt_int(d, 'build'),
            url=str(_req(d, 'url')),
            url_public=_opt_str(d, 'url_public'),
            sha256=_opt_str(d, 'sha256'),
            size=_opt_int(d, 'size'),
            bytes=_opt_int(d, 'bytes'),
            notes=_opt_str(d, 'notes'),
            published_at=_opt_str(d, 'published_at'),
            patch=(DeltaPatch.from_dict(d['patch']) if d.get('patch') else None),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['version_name'] = self.version_name
        out['version_code'] = self.version_code
        out['build'] = self.build
        out['url'] = self.url
        out['url_public'] = self.url_public
        out['sha256'] = self.sha256
        out['size'] = self.size
        out['bytes'] = self.bytes
        out['notes'] = self.notes
        out['published_at'] = self.published_at
        out['patch'] = self.patch.to_dict() if self.patch else None
        return out

@dataclass
class ProfileSubscription:
    node: str
    profile: str

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ProfileSubscription":
        return cls(
            node=str(_req(d, 'node')),
            profile=str(_req(d, 'profile')),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['node'] = self.node
        out['profile'] = self.profile
        return out


# 帧 `hello`
@dataclass
class Hello:
    op: str
    node: str
    profiles: List[str]
    since_seq: int
    instance: str = None
    agent_version: str = None
    protocol: int = None
    cron: bool = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Hello":
        return cls(
            op=str(_req(d, 'op')),
            instance=_opt_str(d, 'instance'),
            agent_version=_opt_str(d, 'agent_version'),
            protocol=_opt_int(d, 'protocol'),
            node=str(_req(d, 'node')),
            profiles=[str(x) for x in (d.get('profiles') or [])],
            since_seq=int(_req(d, 'since_seq')),
            cron=d.get('cron'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['instance'] = self.instance
        out['agent_version'] = self.agent_version
        out['protocol'] = self.protocol
        out['node'] = self.node
        out['profiles'] = self.profiles
        out['since_seq'] = self.since_seq
        out['cron'] = self.cron
        return out


# 帧 `hello.app`
@dataclass
class HelloApp:
    op: str
    profiles: List[ProfileSubscription]
    since_seq: int
    client_id: str = None
    app_version: str = None
    app_build: int = None
    platform: str = None
    model: str = None
    device_name: str = None
    os_version: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "HelloApp":
        return cls(
            op=str(_req(d, 'op')),
            client_id=_opt_str(d, 'client_id'),
            app_version=_opt_str(d, 'app_version'),
            app_build=_opt_int(d, 'app_build'),
            platform=_opt_str(d, 'platform'),
            model=_opt_str(d, 'model'),
            device_name=_opt_str(d, 'device_name'),
            os_version=_opt_str(d, 'os_version'),
            profiles=[ProfileSubscription.from_dict(x) for x in (d.get('profiles') or [])],
            since_seq=int(_req(d, 'since_seq')),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['client_id'] = self.client_id
        out['app_version'] = self.app_version
        out['app_build'] = self.app_build
        out['platform'] = self.platform
        out['model'] = self.model
        out['device_name'] = self.device_name
        out['os_version'] = self.os_version
        out['profiles'] = [x.to_dict() for x in self.profiles]
        out['since_seq'] = self.since_seq
        return out


# 帧 `hello.ack`
@dataclass
class HelloAck:
    op: str
    cursor: int
    profile: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "HelloAck":
        return cls(
            op=str(_req(d, 'op')),
            cursor=int(_req(d, 'cursor')),
            profile=_opt_str(d, 'profile'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['cursor'] = self.cursor
        out['profile'] = self.profile
        return out


# 帧 `subscribe`
@dataclass
class Subscribe:
    op: str
    profiles: List[ProfileSubscription]

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Subscribe":
        return cls(
            op=str(_req(d, 'op')),
            profiles=[ProfileSubscription.from_dict(x) for x in (d.get('profiles') or [])],
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['profiles'] = [x.to_dict() for x in self.profiles]
        return out


# 帧 `deliver`
@dataclass
class Deliver:
    op: str
    seq: int = None
    msg_id: str = None
    from_: str = None
    from_name: str = None
    target: Target = None
    text: str = None
    media: str = None
    attachments: List[Attachment] = None
    kind: str = None
    meta: Any = None
    at: str = None
    key: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Deliver":
        return cls(
            op=str(_req(d, 'op')),
            seq=_opt_int(d, 'seq'),
            msg_id=_opt_str(d, 'msg_id'),
            from_=_opt_str(d, 'from'),
            from_name=_opt_str(d, 'from_name'),
            target=(Target.from_dict(d['target']) if d.get('target') else None),
            text=_opt_str(d, 'text'),
            media=_opt_str(d, 'media'),
            attachments=[Attachment.from_dict(x) for x in (d.get('attachments') or [])],
            kind=_opt_str(d, 'kind'),
            meta=d.get('meta'),
            at=_opt_str(d, 'at'),
            key=_opt_str(d, 'key'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['seq'] = self.seq
        out['msg_id'] = self.msg_id
        out['from'] = self.from_
        out['from_name'] = self.from_name
        out['target'] = self.target.to_dict() if self.target else None
        out['text'] = self.text
        out['media'] = self.media
        out['attachments'] = [x.to_dict() for x in self.attachments]
        out['kind'] = self.kind
        out['meta'] = self.meta
        out['at'] = self.at
        out['key'] = self.key
        return out


# 帧 `message`
@dataclass
class MessageFrame:
    op: str
    profile: str
    seq: int
    direction: str
    text: str
    at: str
    kind: str = None
    msg_id: str = None
    node: str = None
    meta: Any = None
    delivered_at: str = None
    agent_read_at: str = None
    client_at: int = None
    reply_to: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "MessageFrame":
        return cls(
            op=str(_req(d, 'op')),
            profile=str(_req(d, 'profile')),
            seq=int(_req(d, 'seq')),
            direction=str(_req(d, 'direction')),
            text=str(_req(d, 'text')),
            kind=_opt_str(d, 'kind'),
            msg_id=_opt_str(d, 'msg_id'),
            node=_opt_str(d, 'node'),
            meta=d.get('meta'),
            at=str(_req(d, 'at')),
            delivered_at=_opt_str(d, 'delivered_at'),
            agent_read_at=_opt_str(d, 'agent_read_at'),
            client_at=_opt_int(d, 'client_at'),
            reply_to=_opt_str(d, 'reply_to'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['profile'] = self.profile
        out['seq'] = self.seq
        out['direction'] = self.direction
        out['text'] = self.text
        out['kind'] = self.kind
        out['msg_id'] = self.msg_id
        out['node'] = self.node
        out['meta'] = self.meta
        out['at'] = self.at
        out['delivered_at'] = self.delivered_at
        out['agent_read_at'] = self.agent_read_at
        out['client_at'] = self.client_at
        out['reply_to'] = self.reply_to
        return out


# 帧 `ack`
@dataclass
class Ack:
    op: str
    key: str
    seq: int

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Ack":
        return cls(
            op=str(_req(d, 'op')),
            key=str(_req(d, 'key')),
            seq=int(_req(d, 'seq')),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['key'] = self.key
        out['seq'] = self.seq
        return out


# 帧 `read`
@dataclass
class Read:
    op: str
    key: str
    seq: int
    node: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Read":
        return cls(
            op=str(_req(d, 'op')),
            key=str(_req(d, 'key')),
            node=_opt_str(d, 'node'),
            seq=int(_req(d, 'seq')),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['key'] = self.key
        out['node'] = self.node
        out['seq'] = self.seq
        return out


# 帧 `receipt`
@dataclass
class Receipt:
    op: str
    key: str
    seq: int
    state: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Receipt":
        return cls(
            op=str(_req(d, 'op')),
            key=str(_req(d, 'key')),
            seq=int(_req(d, 'seq')),
            state=_opt_str(d, 'state'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['key'] = self.key
        out['seq'] = self.seq
        out['state'] = self.state
        return out


# 帧 `typing`
@dataclass
class Typing:
    op: str
    key: str
    on: bool

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Typing":
        return cls(
            op=str(_req(d, 'op')),
            key=str(_req(d, 'key')),
            on=bool(_req(d, 'on')),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['key'] = self.key
        out['on'] = self.on
        return out


# 帧 `pull`
@dataclass
class Pull:
    op: str
    key: str = None
    before: int = None
    limit: int = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Pull":
        return cls(
            op=str(_req(d, 'op')),
            key=_opt_str(d, 'key'),
            before=_opt_int(d, 'before'),
            limit=_opt_int(d, 'limit'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['key'] = self.key
        out['before'] = self.before
        out['limit'] = self.limit
        return out


# 帧 `replay`
@dataclass
class Replay:
    op: str
    key: str
    messages: List[Message]
    more: bool = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Replay":
        return cls(
            op=str(_req(d, 'op')),
            key=str(_req(d, 'key')),
            messages=[Message.from_dict(x) for x in (d.get('messages') or [])],
            more=d.get('more'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['key'] = self.key
        out['messages'] = [x.to_dict() for x in self.messages]
        out['more'] = self.more
        return out


# 帧 `message.deleted`
@dataclass
class MessageDeleted:
    op: str
    key: str
    seq: int
    msg_id: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "MessageDeleted":
        return cls(
            op=str(_req(d, 'op')),
            key=str(_req(d, 'key')),
            seq=int(_req(d, 'seq')),
            msg_id=_opt_str(d, 'msg_id'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['key'] = self.key
        out['seq'] = self.seq
        out['msg_id'] = self.msg_id
        return out


# 帧 `error`
@dataclass
class ErrorFrame:
    op: str
    code: str = None
    message: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ErrorFrame":
        return cls(
            op=str(_req(d, 'op')),
            code=_opt_str(d, 'code'),
            message=_opt_str(d, 'message'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['code'] = self.code
        out['message'] = self.message
        return out


# 帧 `ping`
@dataclass
class Ping:
    op: str
    node: str = None
    since_seq: int = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Ping":
        return cls(
            op=str(_req(d, 'op')),
            node=_opt_str(d, 'node'),
            since_seq=_opt_int(d, 'since_seq'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['node'] = self.node
        out['since_seq'] = self.since_seq
        return out


# 帧 `pong`
@dataclass
class Pong:
    op: str

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Pong":
        return cls(
            op=str(_req(d, 'op')),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        return out


# 帧 `auth.challenge`
@dataclass
class AuthChallenge:
    op: str
    nonce: str = None
    ts: int = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "AuthChallenge":
        return cls(
            op=str(_req(d, 'op')),
            nonce=_opt_str(d, 'nonce'),
            ts=_opt_int(d, 'ts'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['nonce'] = self.nonce
        out['ts'] = self.ts
        return out


# 帧 `auth`
@dataclass
class Auth:
    op: str
    nonce: str
    ts: int
    mac: str

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Auth":
        return cls(
            op=str(_req(d, 'op')),
            nonce=str(_req(d, 'nonce')),
            ts=int(_req(d, 'ts')),
            mac=str(_req(d, 'mac')),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['nonce'] = self.nonce
        out['ts'] = self.ts
        out['mac'] = self.mac
        return out


# 帧 `auth.ok`
@dataclass
class AuthOk:
    op: str
    device_id: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "AuthOk":
        return cls(
            op=str(_req(d, 'op')),
            device_id=_opt_str(d, 'device_id'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['device_id'] = self.device_id
        return out


# 帧 `device.revoked`
@dataclass
class DeviceRevoked:
    op: str
    device_id: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "DeviceRevoked":
        return cls(
            op=str(_req(d, 'op')),
            device_id=_opt_str(d, 'device_id'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['device_id'] = self.device_id
        return out


# 帧 `approval`
@dataclass
class Approval:
    op: str
    profile: str
    seq: int
    direction: str
    text: str = None
    kind: str = None
    meta: Any = None
    node: str = None
    at: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Approval":
        return cls(
            op=str(_req(d, 'op')),
            profile=str(_req(d, 'profile')),
            seq=int(_req(d, 'seq')),
            direction=str(_req(d, 'direction')),
            text=_opt_str(d, 'text'),
            kind=_opt_str(d, 'kind'),
            meta=d.get('meta'),
            node=_opt_str(d, 'node'),
            at=_opt_str(d, 'at'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['profile'] = self.profile
        out['seq'] = self.seq
        out['direction'] = self.direction
        out['text'] = self.text
        out['kind'] = self.kind
        out['meta'] = self.meta
        out['node'] = self.node
        out['at'] = self.at
        return out


# 帧 `approval.resolve`
@dataclass
class ApprovalResolve:
    op: str
    session_key: str
    choice: str
    card_id: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ApprovalResolve":
        return cls(
            op=str(_req(d, 'op')),
            session_key=str(_req(d, 'session_key')),
            card_id=_opt_str(d, 'card_id'),
            choice=str(_req(d, 'choice')),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['session_key'] = self.session_key
        out['card_id'] = self.card_id
        out['choice'] = self.choice
        return out


# 帧 `approval.resolved`
@dataclass
class ApprovalResolved:
    op: str
    seq: int = None
    session_key: str = None
    card_id: str = None
    node: str = None
    profile: str = None
    choice: str = None
    resolved: int = None
    result_text: str = None
    state: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ApprovalResolved":
        return cls(
            op=str(_req(d, 'op')),
            seq=_opt_int(d, 'seq'),
            session_key=_opt_str(d, 'session_key'),
            card_id=_opt_str(d, 'card_id'),
            node=_opt_str(d, 'node'),
            profile=_opt_str(d, 'profile'),
            choice=_opt_str(d, 'choice'),
            resolved=_opt_int(d, 'resolved'),
            result_text=_opt_str(d, 'result_text'),
            state=_opt_str(d, 'state'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['seq'] = self.seq
        out['session_key'] = self.session_key
        out['card_id'] = self.card_id
        out['node'] = self.node
        out['profile'] = self.profile
        out['choice'] = self.choice
        out['resolved'] = self.resolved
        out['result_text'] = self.result_text
        out['state'] = self.state
        return out


# 帧 `card`
@dataclass
class Card:
    op: str
    profile: str
    seq: int
    direction: str
    text: str = None
    kind: str = None
    meta: Any = None
    node: str = None
    at: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Card":
        return cls(
            op=str(_req(d, 'op')),
            profile=str(_req(d, 'profile')),
            seq=int(_req(d, 'seq')),
            direction=str(_req(d, 'direction')),
            text=_opt_str(d, 'text'),
            kind=_opt_str(d, 'kind'),
            meta=d.get('meta'),
            node=_opt_str(d, 'node'),
            at=_opt_str(d, 'at'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['profile'] = self.profile
        out['seq'] = self.seq
        out['direction'] = self.direction
        out['text'] = self.text
        out['kind'] = self.kind
        out['meta'] = self.meta
        out['node'] = self.node
        out['at'] = self.at
        return out


# 帧 `card.resolve`
@dataclass
class CardResolve:
    op: str
    card_id: str
    value: Any = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "CardResolve":
        return cls(
            op=str(_req(d, 'op')),
            card_id=str(_req(d, 'card_id')),
            value=d.get('value'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['card_id'] = self.card_id
        out['value'] = self.value
        return out


# 帧 `card.resolved`
@dataclass
class CardResolved:
    op: str
    card_id: str
    value: Any = None
    seq: int = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "CardResolved":
        return cls(
            op=str(_req(d, 'op')),
            card_id=str(_req(d, 'card_id')),
            value=d.get('value'),
            seq=_opt_int(d, 'seq'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['card_id'] = self.card_id
        out['value'] = self.value
        out['seq'] = self.seq
        return out


# 帧 `audit`
@dataclass
class Audit:
    op: str
    seq: int = None
    node: str = None
    profile: str = None
    tool_name: str = None
    status: str = None
    result_summary: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Audit":
        return cls(
            op=str(_req(d, 'op')),
            seq=_opt_int(d, 'seq'),
            node=_opt_str(d, 'node'),
            profile=_opt_str(d, 'profile'),
            tool_name=_opt_str(d, 'tool_name'),
            status=_opt_str(d, 'status'),
            result_summary=_opt_str(d, 'result_summary'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['seq'] = self.seq
        out['node'] = self.node
        out['profile'] = self.profile
        out['tool_name'] = self.tool_name
        out['status'] = self.status
        out['result_summary'] = self.result_summary
        return out


# 帧 `card.choice`
@dataclass
class CardChoice:
    op: str
    label: str = None
    value: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "CardChoice":
        return cls(
            op=str(_req(d, 'op')),
            label=_opt_str(d, 'label'),
            value=_opt_str(d, 'value'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['label'] = self.label
        out['value'] = self.value
        return out


# 帧 `conversation.deleted`
@dataclass
class ConversationDeleted:
    op: str
    node: str = None
    profile: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ConversationDeleted":
        return cls(
            op=str(_req(d, 'op')),
            node=_opt_str(d, 'node'),
            profile=_opt_str(d, 'profile'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['node'] = self.node
        out['profile'] = self.profile
        return out


# 帧 `handoff.alert`
@dataclass
class HandoffAlert:
    op: str
    profile: str = None
    models: Any = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "HandoffAlert":
        return cls(
            op=str(_req(d, 'op')),
            profile=_opt_str(d, 'profile'),
            models=d.get('models'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['profile'] = self.profile
        out['models'] = self.models
        return out


# 帧 `handoff.config`
@dataclass
class HandoffConfig:
    op: str
    enabled: bool = None
    models: Any = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "HandoffConfig":
        return cls(
            op=str(_req(d, 'op')),
            enabled=d.get('enabled'),
            models=d.get('models'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['enabled'] = self.enabled
        out['models'] = self.models
        return out


# 帧 `handoff.progress`
@dataclass
class HandoffProgress:
    op: str
    node: str = None
    profile: str = None
    step: str = None
    note: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "HandoffProgress":
        return cls(
            op=str(_req(d, 'op')),
            node=_opt_str(d, 'node'),
            profile=_opt_str(d, 'profile'),
            step=_opt_str(d, 'step'),
            note=_opt_str(d, 'note'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['node'] = self.node
        out['profile'] = self.profile
        out['step'] = self.step
        out['note'] = self.note
        return out


# 帧 `handoff.resolved`
@dataclass
class HandoffResolved:
    op: str
    node: str = None
    profile: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "HandoffResolved":
        return cls(
            op=str(_req(d, 'op')),
            node=_opt_str(d, 'node'),
            profile=_opt_str(d, 'profile'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['node'] = self.node
        out['profile'] = self.profile
        return out


# 帧 `handoff.running`
@dataclass
class HandoffRunning:
    op: str
    node: str = None
    profile: str = None
    started: bool = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "HandoffRunning":
        return cls(
            op=str(_req(d, 'op')),
            node=_opt_str(d, 'node'),
            profile=_opt_str(d, 'profile'),
            started=d.get('started'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['node'] = self.node
        out['profile'] = self.profile
        out['started'] = self.started
        return out


# 帧 `manifest`
@dataclass
class Manifest:
    op: str
    node: str = None
    apps: Any = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Manifest":
        return cls(
            op=str(_req(d, 'op')),
            node=_opt_str(d, 'node'),
            apps=d.get('apps'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['node'] = self.node
        out['apps'] = self.apps
        return out


# 帧 `manifest.remove`
@dataclass
class ManifestRemove:
    op: str
    node: str = None
    slug: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ManifestRemove":
        return cls(
            op=str(_req(d, 'op')),
            node=_opt_str(d, 'node'),
            slug=_opt_str(d, 'slug'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['node'] = self.node
        out['slug'] = self.slug
        return out


# 帧 `manifest.upsert`
@dataclass
class ManifestUpsert:
    op: str
    node: str = None
    apps: Any = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ManifestUpsert":
        return cls(
            op=str(_req(d, 'op')),
            node=_opt_str(d, 'node'),
            apps=d.get('apps'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['node'] = self.node
        out['apps'] = self.apps
        return out


# 帧 `models`
@dataclass
class Models:
    op: str
    node: str = None
    providers: Any = None
    typing: bool = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Models":
        return cls(
            op=str(_req(d, 'op')),
            node=_opt_str(d, 'node'),
            providers=d.get('providers'),
            typing=d.get('typing'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['node'] = self.node
        out['providers'] = self.providers
        out['typing'] = self.typing
        return out


# 帧 `presence`
@dataclass
class Presence:
    op: str
    node: str = None
    online: bool = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Presence":
        return cls(
            op=str(_req(d, 'op')),
            node=_opt_str(d, 'node'),
            online=d.get('online'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['node'] = self.node
        out['online'] = self.online
        return out


# 帧 `relay.closed`
@dataclass
class RelayClosed:
    op: str
    id: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "RelayClosed":
        return cls(
            op=str(_req(d, 'op')),
            id=_opt_str(d, 'id'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['id'] = self.id
        return out


# 帧 `relay.data`
@dataclass
class RelayData:
    op: str
    id: str = None
    data: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "RelayData":
        return cls(
            op=str(_req(d, 'op')),
            id=_opt_str(d, 'id'),
            data=_opt_str(d, 'data'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['id'] = self.id
        out['data'] = self.data
        return out


# 帧 `relay.error`
@dataclass
class RelayError:
    op: str
    id: str = None
    error: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "RelayError":
        return cls(
            op=str(_req(d, 'op')),
            id=_opt_str(d, 'id'),
            error=_opt_str(d, 'error'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['id'] = self.id
        out['error'] = self.error
        return out


# 帧 `server.restarting`
@dataclass
class ServerRestarting:
    op: str
    at: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ServerRestarting":
        return cls(
            op=str(_req(d, 'op')),
            at=_opt_str(d, 'at'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['at'] = self.at
        return out


# 帧 `stop`
@dataclass
class Stop:
    op: str
    profile: str = None
    target: Any = None
    ok: bool = None
    error: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Stop":
        return cls(
            op=str(_req(d, 'op')),
            profile=_opt_str(d, 'profile'),
            target=d.get('target'),
            ok=d.get('ok'),
            error=_opt_str(d, 'error'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['profile'] = self.profile
        out['target'] = self.target
        out['ok'] = self.ok
        out['error'] = self.error
        return out


# 帧 `stop.ack`
@dataclass
class StopAck:
    op: str
    profile: str = None
    target: Any = None
    stopped: bool = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "StopAck":
        return cls(
            op=str(_req(d, 'op')),
            profile=_opt_str(d, 'profile'),
            target=d.get('target'),
            stopped=d.get('stopped'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['profile'] = self.profile
        out['target'] = self.target
        out['stopped'] = self.stopped
        return out


# 帧 `stream`
@dataclass
class Stream:
    op: str
    text: str
    seq: int = None
    node: str = None
    profile: str = None
    kind: str = None
    direction: str = None
    final: bool = None
    reply_to: str = None
    msg_id: str = None
    audit: Any = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Stream":
        return cls(
            op=str(_req(d, 'op')),
            seq=_opt_int(d, 'seq'),
            node=_opt_str(d, 'node'),
            profile=_opt_str(d, 'profile'),
            text=str(_req(d, 'text')),
            kind=_opt_str(d, 'kind'),
            direction=_opt_str(d, 'direction'),
            final=d.get('final'),
            reply_to=_opt_str(d, 'reply_to'),
            msg_id=_opt_str(d, 'msg_id'),
            audit=d.get('audit'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['op'] = self.op
        out['seq'] = self.seq
        out['node'] = self.node
        out['profile'] = self.profile
        out['text'] = self.text
        out['kind'] = self.kind
        out['direction'] = self.direction
        out['final'] = self.final
        out['reply_to'] = self.reply_to
        out['msg_id'] = self.msg_id
        out['audit'] = self.audit
        return out


# HTTP `GET /api/v1/app-version`
@dataclass
class HttpAppVersion:
    version_name: str
    version_code: int
    url: str
    platform: str = None
    build: int = None
    url_public: str = None
    sha256: str = None
    size: int = None
    bytes: int = None
    notes: str = None
    published_at: str = None
    patch: DeltaPatch = None
    debug: Release = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "HttpAppVersion":
        return cls(
            platform=_opt_str(d, 'platform'),
            version_name=str(_req(d, 'version_name')),
            version_code=int(_req(d, 'version_code')),
            build=_opt_int(d, 'build'),
            url=str(_req(d, 'url')),
            url_public=_opt_str(d, 'url_public'),
            sha256=_opt_str(d, 'sha256'),
            size=_opt_int(d, 'size'),
            bytes=_opt_int(d, 'bytes'),
            notes=_opt_str(d, 'notes'),
            published_at=_opt_str(d, 'published_at'),
            patch=(DeltaPatch.from_dict(d['patch']) if d.get('patch') else None),
            debug=(Release.from_dict(d['debug']) if d.get('debug') else None),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['platform'] = self.platform
        out['version_name'] = self.version_name
        out['version_code'] = self.version_code
        out['build'] = self.build
        out['url'] = self.url
        out['url_public'] = self.url_public
        out['sha256'] = self.sha256
        out['size'] = self.size
        out['bytes'] = self.bytes
        out['notes'] = self.notes
        out['published_at'] = self.published_at
        out['patch'] = self.patch.to_dict() if self.patch else None
        out['debug'] = self.debug.to_dict() if self.debug else None
        return out


# HTTP `GET /api/v1/endpoints`
@dataclass
class HttpEndpoints:
    endpoints: List[str]
    cert_pin: str = None
    cert_pins: List[str] = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "HttpEndpoints":
        return cls(
            endpoints=[str(x) for x in (d.get('endpoints') or [])],
            cert_pin=_opt_str(d, 'cert_pin'),
            cert_pins=[str(x) for x in (d.get('cert_pins') or [])],
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['endpoints'] = self.endpoints
        out['cert_pin'] = self.cert_pin
        out['cert_pins'] = self.cert_pins
        return out


# HTTP `POST /api/v1/send`
@dataclass
class HttpSend:
    key: str
    text: str
    client_msg_id: str = None
    reply_to: str = None
    attachments: List[Attachment] = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "HttpSend":
        return cls(
            key=str(_req(d, 'key')),
            text=str(_req(d, 'text')),
            client_msg_id=_opt_str(d, 'client_msg_id'),
            reply_to=_opt_str(d, 'reply_to'),
            attachments=[Attachment.from_dict(x) for x in (d.get('attachments') or [])],
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['key'] = self.key
        out['text'] = self.text
        out['client_msg_id'] = self.client_msg_id
        out['reply_to'] = self.reply_to
        out['attachments'] = [x.to_dict() for x in self.attachments]
        return out


# HTTP `GET /api/v1/messages`
@dataclass
class HttpMessagesPage:
    messages: List[Message]
    more: bool = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "HttpMessagesPage":
        return cls(
            messages=[Message.from_dict(x) for x in (d.get('messages') or [])],
            more=d.get('more'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['messages'] = [x.to_dict() for x in self.messages]
        out['more'] = self.more
        return out


# HTTP `POST /api/v1/pairing/redeem`
@dataclass
class HttpPairingRedeem:
    code: str
    device_name: str = None
    platform: str = None
    model: str = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "HttpPairingRedeem":
        return cls(
            code=str(_req(d, 'code')),
            device_name=_opt_str(d, 'device_name'),
            platform=_opt_str(d, 'platform'),
            model=_opt_str(d, 'model'),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        out['code'] = self.code
        out['device_name'] = self.device_name
        out['platform'] = self.platform
        out['model'] = self.model
        return out
