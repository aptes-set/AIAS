#!/bin/sh
set -u
echo 'deb http://mirrors.aliyun.com/kali kali-rolling main contrib non-free non-free-firmware' > /etc/apt/sources.list
apt-get update -qq
mkdir -p /artifacts/apt
for p in metasploit-framework exploitdb nmap masscan ffuf gobuster nikto sqlmap john hashcat tshark gdb gcc binutils radare2 binwalk steghide exiftool amass theharvester proxychains4 socat netcat-openbsd ruby golang zaproxy; do
  if apt-get install --download-only -y --no-install-recommends "$p" >/tmp/apt.log 2>&1; then
    echo "OK $p"
  else
    echo "MISS $p"
  fi
done
cp /var/cache/apt/archives/*.deb /artifacts/apt/ 2>/dev/null || true
ls /artifacts/apt | wc -l
