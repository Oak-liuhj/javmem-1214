-- 点名共享（H3.4，D256 第 4 节 C）：主人点名一条事实或关系，javmem 在通用区写一条新的，原来那条不动。
--
-- 共享出去的那句话 javmem 打成一个只有一句话的小包（来源登记 share: true 的那条来源），收进来只进原文层；共享出去的
-- 事实（关系）照主人点头的那一份写成说法，证据就是小包里那一句。这张表记每一次共享：出自哪一条（原条的编号、范围、
-- 证据的指纹，原句不抄）、共享出去的样子、主人点头的指纹、现在的状态。只加表，以前的数据不动。
--
-- 状态：pending 记下了、小包或者说法还没写完（中途断了，下一次 javmem share 接着做）；active 共享着；hidden 原条撤回了，
-- 小包跟着撤回、藏着，等主人定；undone 收回了（主人收回、定了删掉）；purged 小包彻底删除了，字也抹掉了。
CREATE TABLE shares (
    share_id          INTEGER PRIMARY KEY,                    -- 共享编号（这本账里从 1 数）
    kind              TEXT NOT NULL CHECK (kind IN ('fact', 'relation')),
    state             TEXT NOT NULL CHECK (state IN ('pending', 'active', 'hidden', 'undone', 'purged')),
    packet_id         TEXT NOT NULL UNIQUE,                   -- 小包的包号
    item_id           TEXT,                                   -- 共享出去的那条（写成了才有）
    origin_id         TEXT NOT NULL,                          -- 原条的编号
    origin_partitions TEXT NOT NULL,                          -- 原条的可见范围：分区，JSON 列表
    origin_sensitive  TEXT NOT NULL,                          -- 原条的可见范围：敏感标记，JSON 列表
    origin_prints     TEXT NOT NULL,                          -- 原条证据的指纹，JSON 列表：packet_id、revision、sentence_id、sentence_hash、message_id
    origin_shape      TEXT NOT NULL,                          -- 原条共享那时的样子，JSON：主体、属性、值、时间、状态（不抄文字）
    content           TEXT NOT NULL,                          -- 共享出去的那句话（就是小包里那一句；彻底删除以后抹成空的）
    shape             TEXT NOT NULL,                          -- 共享出去的那条的样子，JSON：主体、属性、值、时间、涉及的实体和角色
    names             TEXT NOT NULL DEFAULT '[]',             -- 带出去的名字，JSON 列表：entity_id、name
    rewritten         INTEGER NOT NULL CHECK (rewritten IN (0, 1)),  -- 主人改写过那句话
    sensitive_ok      INTEGER NOT NULL CHECK (sensitive_ok IN (0, 1)),  -- 原条带敏感标记、主人多确认过一次
    fingerprint       TEXT NOT NULL,                          -- 主人看过、点头的那一份的指纹
    followed          TEXT NOT NULL DEFAULT '{}',             -- 原条变了、问过主人的那几样，JSON（主人定了照旧的不再问）
    shared_at         TEXT NOT NULL,                          -- 共享的时刻（小包那一句的说话时间）
    hidden_at         TEXT,
    undone_at         TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);
CREATE INDEX shares_by_origin ON shares (origin_id);
CREATE INDEX shares_by_item ON shares (item_id) WHERE item_id IS NOT NULL;
