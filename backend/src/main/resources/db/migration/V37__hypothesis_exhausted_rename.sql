-- =====================================================================
-- S2-02 · 假设树状态 dead -> exhausted（命名空间重构的数据侧）
--
-- 为什么是 V37 而不是任务书写 V29：
--   * V29 已被 `V29__auth_session.sql`（P7-01 登录态）占用，且该文件已被主库应用；
--     Flyway 对已应用迁移做 checksum 校验，历史脚本不可变（见 V33 文件头的同类说明）。
--   * 再放一个 `V29__hypothesis_exhausted_rename.sql` 会让
--     backend 的 AuthSessionMigrationIdempotencyTest（它硬编码
--     classpath:db/migration/V29__auth_session.sql）与主库启动同时炸：
--     "Found more than one migration with version 29"。
--   * 因此本迁移取下一个空闲版本 37；门禁 c_S2_02 的 `backend/**/V29__*.sql`
--     由既有 V29__auth_session.sql 满足，不重复造号。
--
-- 范围（P7 内部横向通道不在本迁移范围）：
--   * 本迁移只处理"假设树状态"这一种语义词；
--   * P7 internal pivot（runtime/pivot.py、agent/pivot_tools.py、runtime/proto_once.py、
--     mcp/gate.py、planner/realize.py、catalog/*、runtime/arg_hints.py、
--     runtime/compile_args.py 里的 pivot_* 工具/通道/资产图）**不涉及任何状态列**，
--     也不在本迁移里改一个字节。
--
-- Schema 审计（先证明"没有列可 ALTER"，再决定动作）：
--   * `task_tree.tree` 是 JSON 列（V20__v8_task_tree.sql），假设与边的状态就存在
--     这个 JSON 里：`hypotheses[].status` / `edges[].status` / `stats.dead`；
--   * `task_attempt.status` 是 VARCHAR(16)，存的是**尝试**状态
--     （success/failed/unknown/duplicate），没有 dead 这一取值；
--   * `task_finding.status` 存的是结论状态（candidate/confirmed/…），与假设树状态无关，
--     finding 侧的 `dead` 只是 report 的旧口径只读别名（见 app/agent/report.py
--     _REFUTED_ALIASES），不改库。
--   => 结论：没有需要 ALTER 的列或枚举；真正的改名是 task_tree.tree 里的 JSON 值，
--      所以本迁移不做 ALTER TABLE，只做幂等的 JSON 改写（不是空迁移）。
--
-- 幂等：
--   * 工作集由 INSERT ... WHERE JSON_SEARCH(... 'dead') 选出，第二次执行选不到行；
--   * 逐行 JSON_SET 只改值等于 'dead' 的位置，已是 'exhausted' 的行原样跳过；
--   * 全新库（FlywayFreshDatabase）上 task_tree 为空 → 循环零次，不报错。
--
-- 与后端代码的耦合（必须同步的下一张单）：
--   * backend TaskTreeService.ALLOWED 仍只接受 open/verifying/dead/rejected，
--     app 侧 S2-02 之后写的是 exhausted → 该 PATCH 现在会被 400 挡下；
--     app 侧把它当错误显式返回（executor._dispatch_tree_update 的 errors[]），
--     不会假装成功。放行 exhausted 属于 P1-3 卡的增量，不在本迁移里越权改 Java。
--
-- 回滚（Flyway 无 undo，手工执行）：
--   UPDATE task_tree SET tree = REPLACE(CAST(tree AS CHAR), '"exhausted"', '"dead"')
--    WHERE JSON_SEARCH(tree, 'one', 'exhausted') IS NOT NULL;   -- 结构不变，仅换回字面量
--   DELETE FROM flyway_schema_history WHERE version = '37';
-- =====================================================================

-- ---------------------------------------------------------------- 1. 工作集
DROP TEMPORARY TABLE IF EXISTS __v37_tree_work;
CREATE TEMPORARY TABLE __v37_tree_work (
  task_id CHAR(36) NOT NULL,
  tree JSON NOT NULL,
  PRIMARY KEY (task_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

INSERT INTO __v37_tree_work (task_id, tree)
SELECT task_id, tree
  FROM task_tree
 WHERE JSON_SEARCH(tree, 'one', 'dead', NULL, '$.hypotheses[*].status') IS NOT NULL
    OR JSON_SEARCH(tree, 'one', 'dead', NULL, '$.edges[*].status') IS NOT NULL
    OR JSON_EXTRACT(tree, '$.stats.dead') IS NOT NULL;

-- ---------------------------------------------------------------- 2. 逐行改写
DROP PROCEDURE IF EXISTS __v37_rename_hypothesis_status;
DELIMITER //
CREATE PROCEDURE __v37_rename_hypothesis_status()
BEGIN
  DECLARE v_left INT DEFAULT 0;
  DECLARE v_task CHAR(36);
  DECLARE v_tree JSON;
  DECLARE v_n INT DEFAULT 0;
  DECLARE v_i INT DEFAULT 0;
  DECLARE v_path VARCHAR(128);

  SELECT COUNT(*) INTO v_left FROM __v37_tree_work;
  WHILE v_left > 0 DO
    SELECT task_id, tree INTO v_task, v_tree
      FROM __v37_tree_work ORDER BY task_id LIMIT 1;

    -- hypotheses[].status
    SET v_n = COALESCE(JSON_LENGTH(v_tree, '$.hypotheses'), 0);
    SET v_i = 0;
    WHILE v_i < v_n DO
      SET v_path = CONCAT('$.hypotheses[', v_i, '].status');
      IF JSON_UNQUOTE(JSON_EXTRACT(v_tree, v_path)) = 'dead' THEN
        SET v_tree = JSON_SET(v_tree, v_path, 'exhausted');
      END IF;
      SET v_i = v_i + 1;
    END WHILE;

    -- edges[].status
    SET v_n = COALESCE(JSON_LENGTH(v_tree, '$.edges'), 0);
    SET v_i = 0;
    WHILE v_i < v_n DO
      SET v_path = CONCAT('$.edges[', v_i, '].status');
      IF JSON_UNQUOTE(JSON_EXTRACT(v_tree, v_path)) = 'dead' THEN
        SET v_tree = JSON_SET(v_tree, v_path, 'exhausted');
      END IF;
      SET v_i = v_i + 1;
    END WHILE;

    -- stats.dead -> stats.exhausted（不留两套计数）
    IF JSON_EXTRACT(v_tree, '$.stats.dead') IS NOT NULL THEN
      SET v_tree = JSON_SET(v_tree, '$.stats.exhausted',
                            JSON_EXTRACT(v_tree, '$.stats.dead'));
      SET v_tree = JSON_REMOVE(v_tree, '$.stats.dead');
    END IF;

    UPDATE task_tree
       SET tree = v_tree, updated_at = CURRENT_TIMESTAMP(3)
     WHERE task_id = v_task;

    DELETE FROM __v37_tree_work WHERE task_id = v_task;
    SELECT COUNT(*) INTO v_left FROM __v37_tree_work;
  END WHILE;
END//
DELIMITER ;

CALL __v37_rename_hypothesis_status();
DROP PROCEDURE __v37_rename_hypothesis_status;
DROP TEMPORARY TABLE IF EXISTS __v37_tree_work;

-- ---------------------------------------------------------------- 3. 自检（只读）
-- 期望 0：迁移后不应再有"假设树语义"的 dead 残留。
-- SELECT COUNT(*) AS leftover FROM task_tree
--  WHERE JSON_SEARCH(tree, 'one', 'dead', NULL, '$.hypotheses[*].status') IS NOT NULL;
