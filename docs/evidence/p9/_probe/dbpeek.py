import subprocess

pw = [l.split("=", 1)[1].strip() for l in open(r"D:\projects\AIAS-docker\.env", encoding="utf-8", errors="ignore")
      if l.startswith("MYSQL_ROOT_PASSWORD=")][0]


def q(sql):
    o = subprocess.run(["docker", "exec", "aias-mysql", "mysql", "-uroot", "-p" + pw, "-N", "-e", sql],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return (o.stdout or o.stderr).strip()


print("cols:", q("SELECT GROUP_CONCAT(COLUMN_NAME) FROM information_schema.columns "
                 "WHERE table_schema='aias' AND table_name='task';"))
print("row:", q("SELECT * FROM aias.task;"))
print("count:", q("SELECT COUNT(*) FROM aias.task;"))
print("recent events:", q("SELECT event_type, created_at FROM aias.task_event ORDER BY id DESC LIMIT 5;"))
