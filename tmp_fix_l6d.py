import io
p = "scripts/e2e/verify_p11_l6.py"
s = io.open(p, encoding="utf-8").read()
old = '''    api = Api()
    api.login()
    task_id = ""'''
new = '''    # acceptance.ps1 在每个阶段开始时会 `touch /tmp/runtime.pause`（避免 worker 抢任务）；
    # L6 验的正是 worker 行为，所以本脚本临时解除暂停，退出时原样恢复。
    pause_flag = "/tmp/runtime.pause"
    had_pause = docker("exec", "aias-ai", "sh", "-c", f"test -f {pause_flag}")[0] == 0
    docker("exec", "aias-ai", "sh", "-c", f"rm -f {pause_flag}")

    api = Api()
    api.login()
    task_id = ""'''
assert old in s
s = s.replace(old, new, 1)
old2 = '''    finally:
        cleanup()'''
new2 = '''    finally:
        cleanup()
        if had_pause:
            docker("exec", "aias-ai", "sh", "-c", f"touch {pause_flag}")'''
assert old2 in s
s = s.replace(old2, new2, 1)
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("worker pause handling added")
