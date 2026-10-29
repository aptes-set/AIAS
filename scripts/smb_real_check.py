"""用 impacket 真实 SMB 服务端验证我们的 NTLM/SPNEGO 客户端。"""
import asyncio


async def main():
    from core.protocols import smb

    good = await smb.authenticate("cp2-smb", 445, "testuser", "Passw0rd!")
    bad = await smb.authenticate("cp2-smb", 445, "testuser", "WrongPass")
    print(f"[INFO] good: vulnerable={good.vulnerable} evidence={good.evidence} err={good.error}")
    print(f"[INFO] bad : vulnerable={bad.vulnerable} evidence={bad.evidence} err={bad.error}")
    ok = good.vulnerable is True and bad.vulnerable is False
    print("[PASS] smb_real_ntlm" if ok else "[FAIL] smb_real_ntlm")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
