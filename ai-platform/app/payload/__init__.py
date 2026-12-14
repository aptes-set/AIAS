"""P4-01：payload 弹药层包。

本包只放"可查的弹药与语境先验"，不含执行器、不含判定逻辑：

* :mod:`app.payload.payload_dict` —— 字典冻结（payload 类别 / 五维语境 /
  ``evidence_recipe`` / 四维索引 / 查库协议）；
* ``app.payload.annotator`` —— 语境标注（P4-03，另一单负责，不在本包导入）。

刻意不在这里做 re-export：字典模块的 ``evidence_recipe`` 校验要读运行时冻结
schema（``services.evidence_schema``），那是 lazy import，不该被任意一次
``import app.payload`` 连带触发。
"""
