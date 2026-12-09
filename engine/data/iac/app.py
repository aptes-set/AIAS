"""P12-D IaC 夹具的占位应用入口（只让 Dockerfile 有被 ADD 的目标）。"""
from flask import Flask

app = Flask(__name__)


@app.get("/")
def index():
    return {"fixture": "p12d-iac"}
