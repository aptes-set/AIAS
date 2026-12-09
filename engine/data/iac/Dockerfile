# P12-D 验收夹具：故意违反 CIS Dockerfile 基线，用于 trivy config 真扫描。
# 不要用于生产构建；只被 /app/data/iac 下的扫描用例读取。
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1

WORKDIR /srv

ADD app.py /srv/app.py

RUN pip install --no-cache-dir flask

EXPOSE 8080

CMD ["python", "/srv/app.py"]
