-- 明说才放（D387 ①，主人 12-18 定，D415 九件）：话题里格的话，主人或这个话题的管理人明说了，才抄一份到这个话题的外格
-- （群里用的那一格），对外的机器人才查得到。javmem.outward。
--
-- 明说：对内的机器人把要放的原话和目标群读一遍（带四位记号），本人紧跟着回「确认放出 记号」。javmem 每一轮收件以后从收进来的
-- 原话里找这一对，核是不是本人、在不是能说的地方、管理人放的是不是他自己说过的，核过了写一个小包投进这个话题的放出来源
-- （来源登记 outward: true，区就是外格），照常收、照常抽。跟里面那条没有连线：里面改了、撤了，外面不跟。
-- 撤：同样读回、回「确认撤回 记号」，撤回那个小包（javmem.withdraw 现成那一套）。
--
-- outward_releases 一回放出一行；outward_events 每一句确认（放、撤、主人再确认）一行，拒了的也记（只记原因，不抄原话），
-- 同一句不处理两回。只加表，以前的数据不动。
--
-- 放出的状态：pending 记下了、小包还没收进来（中途断了，下一回接着做）；held 带敏感（标记或者扫到手机号这类），等主人再确认一回；
-- active 放着；undone 撤了；expired 等主人再确认等过了时限，没放。
CREATE TABLE outward_releases (
    outward_id   INTEGER PRIMARY KEY,                        -- 放出编号（这本账里从 1 数）
    topic        TEXT NOT NULL,                              -- 话题（照放出名单 outward.yaml 的键）
    zone         TEXT NOT NULL,                              -- 放到哪一格（外格）
    source       TEXT NOT NULL,                              -- 放出来源
    state        TEXT NOT NULL CHECK (state IN ('pending', 'held', 'active', 'undone', 'expired')),
    by_role      TEXT NOT NULL CHECK (by_role IN ('owner', 'manager')),
    by_name      TEXT NOT NULL,                              -- 主人写“主人”，管理人写名单上的名字
    confirm_ref  TEXT NOT NULL UNIQUE,                       -- 「确认放出」那一句的句子编号
    readback_ref TEXT NOT NULL,                              -- 机器人读回那一句的句子编号
    weak         INTEGER NOT NULL DEFAULT 0 CHECK (weak IN (0, 1)),  -- 认主人不靠员工编号的地方（Grok）确认的
    content      TEXT NOT NULL,                              -- 放出去的原话，JSON 列表（一句一项）
    origin_refs  TEXT NOT NULL DEFAULT '[]',                 -- 里面对上的原句编号，JSON 列表（只在这张表里，对外那一份不写）
    sensitive    TEXT NOT NULL DEFAULT '[]',                 -- 为什么要主人再确认：敏感标记、扫到的种类，JSON 列表
    approve_ref  TEXT,                                       -- 主人再确认的那一句（命令行的写 cli）
    packet_id    TEXT UNIQUE,                                -- 放出去的小包（投了才有）
    packet_hash  TEXT,                                       -- 收进来时这个小包的指纹（packets.content_hash）：每一轮核收着的还是它
    released_at  TEXT,
    undo_ref     TEXT,                                       -- 「确认撤回」那一句（命令行的写 cli）
    undone_by    TEXT,
    undone_at    TEXT,
    notified_state TEXT,                                     -- 告诉主人到哪个状态了（通知文件写成了才记）
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE INDEX outward_releases_by_zone ON outward_releases (zone, state);

CREATE TABLE outward_events (
    event_id    INTEGER PRIMARY KEY,
    ref         TEXT NOT NULL UNIQUE,                        -- 那一句的句子编号（命令行的写 cli:时刻:编号）
    fingerprint TEXT UNIQUE,                                 -- 那一句照内容的指纹：来源、说话的时刻、说话人、折好的字（包换了一版、
                                                             -- 行号挪了，句子编号跟着变，照这个认出是同一句，不处理两回）
    kind        TEXT NOT NULL CHECK (kind IN ('release', 'undo', 'approve')),
    result      TEXT NOT NULL CHECK (result IN ('done', 'held', 'refused')),
    reason      TEXT,                                        -- 拒了的原因（代号，不抄原话）
    outward_id  INTEGER,
    by_role     TEXT,
    by_name     TEXT,
    source      TEXT,
    weak        INTEGER NOT NULL DEFAULT 0 CHECK (weak IN (0, 1)),
    said_at     TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX outward_events_by_time ON outward_events (created_at);
