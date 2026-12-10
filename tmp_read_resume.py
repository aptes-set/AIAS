"""读取简历 docx 的完整内容（段落 + 表格），按原始顺序输出。"""
import sys

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

PATH = r"C:\Users\gmj0x\Desktop\Go Work\附件简历-优化版.docx"


def iter_block_items(parent):
    """按文档顺序产出段落和表格。"""
    from docx.document import Document as _Doc
    from docx.oxml.ns import qn

    if isinstance(parent, _Doc):
        parent_elm = parent.element.body
    else:
        parent_elm = parent._tc
    for child in parent_elm.iterchildren():
        if child.tag == qn("w:p"):
            yield Paragraph(child, parent)
        elif child.tag == qn("w:tbl"):
            yield Table(child, parent)


doc = Document(PATH)
print(f"=== 段落/表格总数: {len(doc.paragraphs)} 段, {len(doc.tables)} 表 ===\n")

idx = 0
for block in iter_block_items(doc):
    if isinstance(block, Paragraph):
        text = block.text.strip()
        style = block.style.name if block.style is not None else ""
        if not text:
            print()
            continue
        idx += 1
        # 标出样式，便于判断层级
        tag = f"[{style}]" if style and style != "Normal" else ""
        runs_info = ""
        if block.runs:
            b = "B" if any(r.bold for r in block.runs if r.bold) else ""
            sz = next((r.font.size.pt for r in block.runs if r.font.size), None)
            if b or sz:
                runs_info = f"  <{b}{sz or ''}>"
        print(f"{idx:3d} {tag}{runs_info} {text}")
    else:
        idx += 1
        print(f"\n--- 表格 #{idx} ({len(block.rows)}x{len(block.columns)}) ---")
        for row in block.rows:
            cells = [c.text.strip().replace("\n", " / ") for c in row.cells]
            print("  | " + " | ".join(cells))
        print("--- 表格结束 ---\n")

# 页数与字数粗估
all_text = "\n".join(p.text for p in doc.paragraphs)
print(f"\n=== 正文字数（不含表格）：{len(all_text)} ===")
