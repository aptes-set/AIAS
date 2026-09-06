import re

path = "core/mq_client.py"
with open(path, "r", encoding="utf-8") as f:
    content = f.read()

# 定位 safe_callback 函数开始和结束（到下一个同级 def 之前）
start = content.index("                def safe_callback(ch, method, properties, body):")
# 找到函数结束：下一个 "                def " 或 "            except" 前
next_def = content.find("\n                def ", start + 1)
if next_def == -1:
    next_def = content.find("\n            except", start + 1)
if next_def == -1:
    raise RuntimeError("未找到函数结束位置")

new_func = '''                def safe_callback(ch, method, properties, body):
                    try:
                        on_message_callback(body)
                        ch.basic_ack(delivery_tag=method.delivery_tag)
                    except Exception as e:
                        logger.error(f"消息处理异常: {e}")
                        ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
'''

content = content[:start] + new_func + content[next_def:]
with open(path, "w", encoding="utf-8") as f:
    f.write(content)

print("替换完成")