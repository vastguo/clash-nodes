#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把 clash/lite.yaml 的节点转成通用分享链接订阅（base64）。

用途：Clash YAML 只有 Clash 系客户端认。sing-box 系（Karing / Hiddify / NekoBox）
      和通用客户端只认 base64 分享链接。本脚本产出 clash/universal.txt，
      内容是 base64(每行一个节点 URI)，几乎所有客户端都能导入。

输出：
  clash/universal.txt   base64 订阅（给 App 的"订阅链接"用）
  clash/nodes.txt       明文 URI 列表（方便手动复制单条节点）
"""
import base64
import json
import os
import sys
import urllib.parse as up

import yaml

SRC = "clash/lite.yaml"
OUT_B64 = "clash/universal.txt"
OUT_TXT = "clash/nodes.txt"

# 通用客户端最容易认的协议；anytls 目前极少客户端支持，一律跳过
SUPPORTED = ("ss", "vmess", "trojan", "vless", "hysteria2", "tuic")


def q(d):
    """按需拼 query，跳过空值"""
    items = [(k, v) for k, v in d.items() if v not in (None, "", False)]
    return ("?" + up.urlencode(items)) if items else ""


def b64(s: str, urlsafe: bool = False) -> str:
    enc = base64.urlsafe_b64encode if urlsafe else base64.b64encode
    return enc(s.encode("utf-8")).decode("ascii").rstrip("=")


def to_uri(p):
    t = p.get("type")
    name = up.quote(str(p.get("name") or ""), safe="")
    host = p.get("server")
    port = p.get("port")
    if not host or not port:
        return None

    if t == "ss":
        method = p.get("cipher") or p.get("method")
        pwd = p.get("password") or ""
        if not method:
            return None
        # SIP002：base64url 不带 padding，避免 '+' '/' '=' 出现在 userinfo 里被客户端截断
        userinfo = b64(f"{method}:{pwd}", urlsafe=True)
        return f"ss://{userinfo}@{host}:{port}#{name}"

    if t == "vmess":
        ws_host = ((p.get("ws-opts") or {}).get("headers") or {}).get("Host", "")
        ws_path = (p.get("ws-opts") or {}).get("path", "")
        net = p.get("network") or "tcp"
        obj = {
            "v": "2",
            "ps": p.get("name") or "",
            "add": host,
            "port": str(port),
            "id": p.get("uuid") or "",
            "aid": str(p.get("alterId") or p.get("aid") or 0),
            "scy": p.get("cipher") or "auto",
            "net": net,
            # type 是伪装类型（none/http/srtp），不是协议名；写成协议名客户端会拒
            "type": "http" if net == "http" else "none",
            "host": ws_host or p.get("servername", ""),
            "path": ws_path,
            "tls": "tls" if p.get("tls") else "",
            "sni": p.get("servername") or "",
            "alpn": ",".join(p.get("alpn") or []),
        }
        return "vmess://" + base64.b64encode(
            json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).decode("ascii")

    if t == "trojan":
        params = {
            "sni": p.get("sni") or p.get("servername"),
            "allowInsecure": 1 if p.get("skip-cert-verify") else None,
            "type": p.get("network") if p.get("network") not in (None, "tcp") else None,
            "path": (p.get("ws-opts") or {}).get("path"),
            "host": (p.get("ws-opts") or {}).get("headers", {}).get("Host"),
        }
        return f"trojan://{up.quote(str(p.get('password') or ''), safe='')}@{host}:{port}{q(params)}#{name}"

    if t == "vless":
        params = {
            "encryption": "none",
            "security": p.get("reality-opts") and "reality" or ("tls" if p.get("tls") else "none"),
            "sni": p.get("servername") or p.get("sni"),
            "fp": p.get("client-fingerprint"),
            "pbk": (p.get("reality-opts") or {}).get("public-key"),
            "sid": (p.get("reality-opts") or {}).get("short-id"),
            "flow": p.get("flow"),
            "type": p.get("network") if p.get("network") not in (None, "tcp") else None,
            "path": (p.get("ws-opts") or {}).get("path"),
            "host": (p.get("ws-opts") or {}).get("headers", {}).get("Host"),
            "serviceName": (p.get("grpc-opts") or {}).get("grpc-service-name"),
            "allowInsecure": 1 if p.get("skip-cert-verify") else None,
        }
        return f"vless://{p.get('uuid')}@{host}:{port}{q(params)}#{name}"

    if t == "hysteria2":
        params = {
            "sni": p.get("sni") or p.get("servername"),
            "insecure": 1 if p.get("skip-cert-verify") else None,
            "obfs": p.get("obfs"),
            "obfs-password": p.get("obfs-password"),
        }
        return f"hysteria2://{up.quote(str(p.get('password') or ''), safe='')}@{host}:{port}{q(params)}#{name}"

    if t == "tuic":
        params = {
            "sni": p.get("sni") or p.get("servername"),
            "alpn": ",".join(p.get("alpn") or []) or None,
            "congestion_control": p.get("congestion-controller"),
            "udp_relay_mode": p.get("udp-relay-mode"),
            "allow_insecure": 1 if p.get("skip-cert-verify") else None,
        }
        return (
            f"tuic://{p.get('uuid')}:{up.quote(str(p.get('password') or ''), safe='')}"
            f"@{host}:{port}{q(params)}#{name}"
        )
    return None


def main():
    if not os.path.exists(SRC):
        print(f"缺少 {SRC}", file=sys.stderr)
        return 1
    cfg = yaml.safe_load(open(SRC, encoding="utf-8")) or {}
    proxies = cfg.get("proxies") or []

    uris, skip = [], {}
    for p in proxies:
        t = p.get("type")
        if t not in SUPPORTED:
            skip[t] = skip.get(t, 0) + 1
            continue
        try:
            u = to_uri(p)
        except Exception:
            skip[f"{t}(error)"] = skip.get(f"{t}(error)", 0) + 1
            continue
        if u:
            uris.append(u)
        else:
            skip[f"{t}(incomplete)"] = skip.get(f"{t}(incomplete)", 0) + 1

    raw = "\n".join(uris) + "\n"
    with open(OUT_TXT, "w", encoding="utf-8") as f:
        f.write(raw)
    with open(OUT_B64, "w", encoding="ascii") as f:
        f.write(base64.b64encode(raw.encode("utf-8")).decode("ascii"))

    print(f"universal: {len(uris)} 条 -> {OUT_B64} ({os.path.getsize(OUT_B64)} 字节)")
    if skip:
        print("跳过:", skip)
    return 0


if __name__ == "__main__":
    sys.exit(main())
