-- ============================================================
-- V15__p4_browser_gadgets.sql
-- P4：Gadget 目录补充（浏览器，upsert）（9 条，覆盖 java/php/python/dotnet/node/browser）
--
-- 本文件由 scripts/gen_catalog_seed.py --gadgets 生成，**请勿手改**。
-- 幂等：INSERT ... ON DUPLICATE KEY UPDATE（同名覆盖修正）。
-- ============================================================

INSERT IGNORE INTO `attack_catalog` (`kind`,`id`,`name`,`domain`,`risk`,`payload`,`version`,`source`) VALUES
 ('gadget','java.cc6','CommonsCollections6 反序列化','java','medium',
  '{"libraries":["commons-collections:3.2.1","commons-collections:3.2.2"],"preconditions":[{"predicate":"can_deserialize","args":{"ecosystem":"java"}},{"predicate":"has_vuln","args":{"component":"commons-collections","range":"<3.2.2"}}],"effects":[{"predicate":"can_exec_cmd","args":{"user":"$user"}}],"verification":{"signal":"oob_callback","channel":"dns","control_required":true},"failure_reasons":["no_cc_on_classpath","jdk_gadget_blocked","serial_filter"]}',1,'internal(ADR-003)'),
 ('gadget','java.jndi','JNDI 注入（Log4j / Fastjson）','java','medium',
  '{"libraries":["log4j-core:<2.17","fastjson:<1.2.83"],"preconditions":[{"predicate":"can_control_input","args":{"kind":"text"}},{"predicate":"has_vuln","args":{"component":"log4j|fastjson","range":"<fixed"}}],"effects":[{"predicate":"can_exec_cmd","args":{"user":"$user"}}],"verification":{"signal":"oob_callback","channel":"ldap","control_required":true},"failure_reasons":["no_outbound","jdk_trusturlcodebase_false","patch_applied"]}',1,'internal(ADR-003)'),
 ('gadget','php.laravel.rce','Laravel 反序列化链','php','medium',
  '{"libraries":["laravel/framework:<8.4.2"],"preconditions":[{"predicate":"can_deserialize","args":{"ecosystem":"php"}},{"predicate":"has_vuln","args":{"component":"laravel/framework","range":"<8.4.2"}}],"effects":[{"predicate":"can_exec_cmd","args":{"user":"$user"}}],"verification":{"signal":"body_regex|oob_callback","control_required":true},"failure_reasons":["app_key_missing","no_gadget","metadata_sanitized"]}',1,'internal(ADR-003)'),
 ('gadget','php.monolog','Monolog 反序列化链','php','medium',
  '{"libraries":["monolog/monolog:<2.0"],"preconditions":[{"predicate":"can_deserialize","args":{"ecosystem":"php"}},{"predicate":"can_write_file","args":{"path":"$phar_path"}},{"predicate":"has_vuln","args":{"component":"monolog/monolog","range":"<2.0"}}],"effects":[{"predicate":"can_exec_cmd","args":{"user":"$user"}}],"verification":{"signal":"oob_callback","control_required":true},"failure_reasons":["phar_disabled","no_gadget"]}',1,'internal(ADR-003)'),
 ('gadget','python.pickle','pickle 反序列化','python','medium',
  '{"libraries":["python:>=3.6"],"preconditions":[{"predicate":"can_deserialize","args":{"ecosystem":"python"}}],"effects":[{"predicate":"can_exec_cmd","args":{"user":"$user"}}],"verification":{"signal":"oob_callback","control_required":true},"failure_reasons":["restricted_unpickler","signed_payload","no_exec"]}',1,'internal(ADR-003)'),
 ('gadget','dotnet.typeconfuse','TypeConfuseDelegate / BinaryFormatter','dotnet','medium',
  '{"libraries":["Newtonsoft.Json:<13.0.1","System.Runtime.Serialization.Formatters"],"preconditions":[{"predicate":"can_deserialize","args":{"ecosystem":"dotnet"}}],"effects":[{"predicate":"can_exec_cmd","args":{"user":"$user"}}],"verification":{"signal":"oob_callback","control_required":true},"failure_reasons":["binder_restricted","formatter_disabled"]}',1,'internal(ADR-003)'),
 ('gadget','node.prototype_pollution','原型链污染 → RCE','node','medium',
  '{"libraries":["lodash:<4.17.21","express:<4.17.3"],"preconditions":[{"predicate":"can_control_input","args":{"kind":"json"}}],"effects":[{"predicate":"can_exec_cmd","args":{"user":"$user"}}],"verification":{"signal":"body_regex|oob_callback","control_required":true},"failure_reasons":["frozen_prototype","no_sink","sanitized_merge"]}',1,'internal(ADR-003)'),
 ('gadget','browser.dom_xss','DOM XSS → 会话窃取 / 浏览器侧 SSRF','browser','medium',
  '{"libraries":["browser:dom","csp:unsafe-inline|missing"],"preconditions":[{"predicate":"can_control_input","args":{"where":"$source","kind":"html"}},{"predicate":"can_reach","args":{"host":"$victim","port":443}}],"effects":[{"predicate":"has_session","args":{"role":"$victim"}},{"predicate":"can_ssrf","args":{"host_port":"$internal"}}],"verification":{"signal":"browser_dialog|oob_callback","control_required":true},"failure_reasons":["csp_blocked","sink_not_reached","httponly_cookie","encoding_sanitized"]}',1,'internal(ADR-003)'),
 ('gadget','browser.electron_node_integration','Electron nodeIntegration → 客户端 RCE','browser','medium',
  '{"libraries":["electron:<12.0.0","electron:<14.0.0"],"preconditions":[{"predicate":"has_vuln","args":{"component":"electron","range":"<12.0.0"}},{"predicate":"can_control_input","args":{"kind":"html"}}],"effects":[{"predicate":"can_exec_cmd","args":{"user":"$client"}},{"predicate":"can_read_file","args":{"path":"*"}}],"verification":{"signal":"oob_callback","control_required":true},"failure_reasons":["context_isolation","node_integration_off","sandbox_on","asar_integrity"]}',1,'internal(ADR-003)')
ON DUPLICATE KEY UPDATE `name`=VALUES(`name`), `payload`=VALUES(`payload`), `version`=VALUES(`version`);

INSERT INTO `schema_migrations` (`version`,`note`)
VALUES ('V15','P4：Gadget 目录（9 条，浏览器）')
ON DUPLICATE KEY UPDATE `note`=VALUES(`note`);
