#!/bin/sh
# B17: 在 CI 同款容器（python:3.11-slim）里装一遍 requirements.txt。
# 与 .github/workflows/skills.yml 的「安装依赖」步骤同一行命令，只是换成固定镜像、
# 脱离本机 Python（本机只有 3.10 / 3.13，3.10 装不上 pillow>=13，3.13 没有 greenlet<4 的 wheel）。
#
# 容器内墙外下载 files.pythonhosted.org 容易 ReadTimeout，所以默认给足超时与重试；
# 需要镜像源时传 PIP_INDEX_URL（github runner 上不需要，本地验证可以设清华源）。
set -eu
python -V
python -m pip install --upgrade pip >/dev/null
python -m pip install --no-cache-dir --default-timeout="${PIP_TIMEOUT:-120}" --retries 5 -r requirements.txt
