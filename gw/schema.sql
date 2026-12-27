-- HermesLink gateway schema (Postgres 14, instance hermeslink-pg).
-- The message store is the authoritative record: the app, the nodes and the audit trail
-- all read from here, so nothing depends on a live socket being up.

CREATE TABLE IF NOT EXISTS nodes (
    node_id        TEXT PRIMARY KEY,
    agent_version  TEXT,
    profiles       JSONB NOT NULL DEFAULT '[]'::jsonb,
    first_seen     TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 节点跑的是哪个 Hermes、哪个插件：`agent_version` 历史上装的是**插件**版本，核心版本当时没人上报，
-- 于是"这台机器的 Hermes 该不该升级"在客户端里无据可查（2026-11-01 owner 提的）。
ALTER TABLE nodes ADD COLUMN IF NOT EXISTS hermes_version TEXT;
ALTER TABLE nodes ADD COLUMN IF NOT EXISTS plugin_version TEXT;

-- (node, profile) IS the chat window: one contact per profile, history forever.
CREATE TABLE IF NOT EXISTS profiles (
    node_id     TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
    profile     TEXT NOT NULL,
    title       TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_active TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (node_id, profile)
);

-- seq is the global monotonic cursor used for since_seq backfill on reconnect.
CREATE TABLE IF NOT EXISTS messages (
    seq        BIGSERIAL PRIMARY KEY,
    node_id    TEXT NOT NULL,
    profile    TEXT NOT NULL,
    direction  TEXT NOT NULL CHECK (direction IN ('app', 'node')),
    msg_id     TEXT,
    reply_to   TEXT,
    kind       TEXT NOT NULL DEFAULT 'message' CHECK (kind IN ('message', 'stream')),
    is_final   BOOLEAN NOT NULL DEFAULT TRUE,
    text       TEXT,
    media      TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- When the user pressed send (epoch ms), carried in the App's send payload.
    -- Display ordering uses this, not seq: with the delayed-send model seq is assigned when the
    -- window expires, so a reply that arrived earlier can get a smaller seq than the message it
    -- answers (report §9-2). seq stays the cursor for paging and read state.
    client_at_ms BIGINT
);
CREATE INDEX IF NOT EXISTS messages_profile_seq_idx ON messages (node_id, profile, seq);
CREATE UNIQUE INDEX IF NOT EXISTS messages_app_msgid_uidx
    ON messages (node_id, msg_id) WHERE direction = 'app' AND msg_id IS NOT NULL;

-- Highest seq the user has read per profile, shared across their devices. One row per
-- profile (the app keys contacts by profile), max-wins on every write. Multi-device read
-- sync rides on this plus the "read" WS broadcast; a device offline during the read picks
-- it up from /api/v1/contacts on its next cold start.
CREATE TABLE IF NOT EXISTS read_state (
    node_id    TEXT,
    profile    TEXT NOT NULL,
    read_seq   BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- v0.4 crosstalk: a read cursor belongs to ONE (node, profile). Keyed by profile alone, reading a
-- chat on one machine cleared the unread badge of every other machine's same-named chat.
ALTER TABLE read_state ADD COLUMN IF NOT EXISTS node_id TEXT;
UPDATE read_state r SET node_id = COALESCE(
    (SELECT p.node_id FROM profiles p WHERE p.profile = r.profile ORDER BY p.last_active DESC LIMIT 1),
    'node-1') WHERE r.node_id IS NULL;
ALTER TABLE read_state ALTER COLUMN node_id SET NOT NULL;
ALTER TABLE read_state DROP CONSTRAINT IF EXISTS read_state_pkey;
ALTER TABLE read_state ADD PRIMARY KEY (node_id, profile);

-- Content-addressed media dedup (秒传): the client hashes a file BEFORE uploading and asks
-- /api/v1/media/check; a hit means the bytes are already here and only the reference is sent.
-- The hash is also the upload integrity check (X-SHA256 vs recomputed) — one field, two jobs.
-- CONSTRAINT: once content is deduped, deleting a file needs reference counting; there is no
-- delete API today, so nothing refcounts yet — do not add deletion without it.
-- Interactive cards (exec approvals): the card payload (actions, session_key, command,
-- and later the tap's resolution) lives in meta; kind 'approval' marks the bubble type.
ALTER TABLE messages DROP CONSTRAINT IF EXISTS messages_kind_check;
ALTER TABLE messages ADD CONSTRAINT messages_kind_check
    CHECK (kind IN ('message', 'stream', 'approval', 'card'));
ALTER TABLE messages ADD COLUMN IF NOT EXISTS meta JSONB;

-- Message v2: ordered attachments per message. JSONB array of
-- {"media_id", "uri", "sha256", "name", "bytes"} — the order in the array is the order the
-- user staged them in the composer, and it matters.
ALTER TABLE messages ADD COLUMN IF NOT EXISTS attachments JSONB;

-- v0.4 UI-1.3 receipts: when the App acknowledged receiving a node message. NULL means "not yet
-- delivered" — the sender's bubble shows one tick vs two. Read state stays in read_state (a cursor),
-- so "read" is derived (seq <= cursor), never a second per-message column that can disagree.
ALTER TABLE messages ADD COLUMN IF NOT EXISTS delivered_at TIMESTAMPTZ;

-- The other half of a receipt: the node handed the message to the agent. Two columns, not one,
-- because "the App has it" and "the agent has read it" happen at different times and both are
-- useful; a single state column would lose the first one the moment the second lands.
ALTER TABLE messages ADD COLUMN IF NOT EXISTS agent_read_at TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS media_hashes (
    sha256     TEXT PRIMARY KEY,
    media_id   TEXT NOT NULL,
    bytes      BIGINT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Audit keeps tool NAME + ARGS + a RESULT SUMMARY only; never the full tool output.
CREATE TABLE IF NOT EXISTS audit (
    seq            BIGSERIAL PRIMARY KEY,
    node_id        TEXT NOT NULL,
    profile        TEXT,
    msg_id         TEXT,
    tool_name      TEXT NOT NULL,
    args           JSONB,
    result_summary TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS audit_node_seq_idx ON audit (node_id, seq);

-- Mini-app manifests published by nodes (see the hermeslink-miniapp skill).
CREATE TABLE IF NOT EXISTS manifest (
    node_id    TEXT NOT NULL,
    slug       TEXT NOT NULL,
    title      TEXT,
    url        TEXT,
    raw        JSONB,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (node_id, slug)
);

-- Share pages: 48h TTL, no token, selection made by the user.
CREATE TABLE IF NOT EXISTS shares (
    share_id    TEXT PRIMARY KEY,
    node_id     TEXT,
    profile     TEXT,
    seq_from    BIGINT,
    seq_to      BIGINT,
    payload     JSONB,
    expires_at  TIMESTAMPTZ NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS shares_expires_idx ON shares (expires_at);

-- Handoff ("compression is blocked, start a fresh session") state. This is SESSION-level, not
-- device-level: the agent's warning is a normal node message that the gateway stores, so "is this
-- profile in a handoff right now?" must be answered by one authority every device reads —
-- otherwise one phone starting the handoff leaves the banner clickable on another, and two devices
-- could both fire the sequence (owner-reported). States:
--   pending  — a compression warning arrived, the banner shows "立即交接".
--   running  — some device CAS'd pending->running; OTHER devices show "交接已在其他端处理".
--   resolved — the sequence finished or the alert was dismissed; banner gone everywhere.
CREATE TABLE IF NOT EXISTS handoff_state (
    node_id    TEXT,
    profile    TEXT NOT NULL,
    state      TEXT NOT NULL DEFAULT 'pending'
               CHECK (state IN ('pending', 'running', 'resolved')),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE handoff_state ADD COLUMN IF NOT EXISTS node_id TEXT;
UPDATE handoff_state h SET node_id = COALESCE(
    (SELECT p.node_id FROM profiles p WHERE p.profile = h.profile ORDER BY p.last_active DESC LIMIT 1),
    'node-1') WHERE h.node_id IS NULL;
ALTER TABLE handoff_state ALTER COLUMN node_id SET NOT NULL;
ALTER TABLE handoff_state DROP CONSTRAINT IF EXISTS handoff_state_pkey;
ALTER TABLE handoff_state ADD PRIMARY KEY (node_id, profile);

-- Orphan-proof the manifest. A node's apps are its own: when the node row goes, its manifest must
-- go with it. Without the FK, a deleted node left its entries behind and every device's app list
-- kept showing apps nobody serves (measured on the dev DB: 38 rows for nodes that no longer
-- existed, all slug 'stockscan', after test runs had cleaned up only their own messages).
DELETE FROM manifest m
 WHERE NOT EXISTS (SELECT 1 FROM nodes n WHERE n.node_id = m.node_id);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'manifest_node_id_fkey') THEN
        ALTER TABLE manifest
            ADD CONSTRAINT manifest_node_id_fkey
            FOREIGN KEY (node_id) REFERENCES nodes (node_id) ON DELETE CASCADE;
    END IF;
END $$;

-- R5 配对码：给外部用户一条不用手抄 43 位令牌的路。
-- 存的是码的哈希而不是码本身（库被读走也换不到凭据），一次性、带过期时间，兑换即删。
CREATE TABLE IF NOT EXISTS pairing_codes (
    code_hash    TEXT PRIMARY KEY,
    app_token    TEXT NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at   TIMESTAMPTZ NOT NULL,
    used_at      TIMESTAMPTZ,
    used_from    TEXT
);
CREATE INDEX IF NOT EXISTS pairing_codes_expiry ON pairing_codes (expires_at);

-- v0.3 §1 设备级凭证：身份 = 凭证，不是帧里的自报字段。
-- 为什么这里存 secret 而不是哈希：握手校验是 HMAC(secret, …)，服务端必须持有密钥本身才能验签；
-- 存哈希就验不了。它与 app_token 同属「库或 env 被读走即失守」的一类凭据——真正的分界点是
-- 「每台设备一把、可单独吊销」，而不是「泄露后无法使用」。
-- peer 只用于排障，永远不作为身份依据（见计划 §1）。
CREATE TABLE IF NOT EXISTS devices (
    device_id    TEXT PRIMARY KEY,
    secret       TEXT,                       -- NULL = legacy 行（共享 token，没有独立身份）
    kind         TEXT NOT NULL DEFAULT 'device' CHECK (kind IN ('device', 'legacy')),
    platform     TEXT,
    model        TEXT,
    device_name  TEXT,                       -- 用户可见的设备名（hello 里带，纯展示，不参与鉴权）
    os_version   TEXT,
    app_version  TEXT,
    app_build    BIGINT,
    client_id    TEXT,
    first_seen   TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen    TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at   TIMESTAMPTZ,
    peer         TEXT
);
CREATE INDEX IF NOT EXISTS devices_last_seen_idx ON devices (last_seen DESC);

-- One secret per node, so a single machine can be revoked without rotating every other node's
-- credential. The shared HERMESLINK_NODE_TOKEN stays valid as the migration fallback until every
-- node carries its own (then HERMESLINK_NODE_TOKEN_STRICT=1 turns the fallback off).
-- Only the hash is stored: the credential is shown once, at issue time.
CREATE TABLE IF NOT EXISTS node_credentials (
    node_id     TEXT PRIMARY KEY,
    secret_hash TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at  TIMESTAMPTZ
);

-- 客户端自采事件（2026-11-02）：渲染/加载/连接这类"用户能感觉到、服务端看不见"的数据。
-- 只写不读的路径，读走 SQL/CLI；kind 白名单在 app.py 里，payload 是客户端快照的最小集。
CREATE TABLE IF NOT EXISTS client_events (
    id          BIGSERIAL PRIMARY KEY,
    device_id   TEXT NOT NULL,
    kind        TEXT NOT NULL,
    node_id     TEXT,
    profile     TEXT,
    app_version TEXT,
    app_build   BIGINT,
    payload     JSONB NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS client_events_created ON client_events (created_at DESC);
CREATE INDEX IF NOT EXISTS client_events_dedupe ON client_events (device_id, kind, created_at DESC);

-- 决策面板（P-1）：agent 把「需要用户拍板」的事写成一等记录，而不是埋在一条聊天消息里。
-- id 由服务端序列分配（D-1、D-2…），客户端只消费；options 是有序选项数组，顺序即展示顺序。
-- 状态只有三态：pending（待定）/ decided（已决）/ deferred（推迟）；decided_* 是决议的完整记录，
-- 与 status 分开存，推迟后再决议不会丢掉上一次的选项（重开面板时仍能看到做过什么）。
CREATE SEQUENCE IF NOT EXISTS decisions_id_seq;
CREATE TABLE IF NOT EXISTS decisions (
    id              TEXT PRIMARY KEY,
    profile         TEXT NOT NULL DEFAULT '',
    title           TEXT NOT NULL,
    background      TEXT,
    options         JSONB NOT NULL DEFAULT '[]'::jsonb,
    recommendation  TEXT,
    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'decided', 'deferred')),
    session_id      TEXT,
    message_seq     BIGINT,
    due_at          TIMESTAMPTZ,
    decided_option  TEXT,
    decided_note    TEXT,
    decided_at      TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS decisions_profile_created
    ON decisions (profile, created_at DESC);
CREATE INDEX IF NOT EXISTS decisions_status_created
    ON decisions (status, created_at DESC);
