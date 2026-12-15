#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全网免费 Clash 节点聚合 + 真实可用性测速。

1. 从多个公开源（clashshare + GitHub 日更仓库）抓取节点
2. 去重、规范化
3. 用 mihomo 内核做真实代理测速（HTTP 204 探测，不是简单 ping）
4. 只保留能真正跑通的节点，按延迟排序输出 Clash/Mihomo 配置
"""
import datetime as dt
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import yaml

UA = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"
WORK = os.path.dirname(os.path.abspath(__file__))
MIHOMO = os.path.join(WORK, "mihomo")
API = "http://127.0.0.1:9090"
SECRET = "hb-test"

STATIC_SOURCES = [
    "https://raw.githubusercontent.com/ermaozi/get_subscribe/main/subscribe/clash.yml",
    "https://raw.githubusercontent.com/peasoft/NoMoreWalls/master/list.yml",
    "https://raw.githubusercontent.com/ripaojiedian/freenode/main/clash",
    "https://raw.githubusercontent.com/chengaopan/AutoMergePublicNodes/master/list.yml",
    "https://raw.githubusercontent.com/anaer/Sub/main/clash.yaml",
    "https://raw.githubusercontent.com/ts-sf/fly/main/clash",
    "https://raw.githubusercontent.com/Barabama/FreeNodes/main/nodes/clashmeta.yaml",
    "https://raw.githubusercontent.com/mahdibland/ShadowsocksAggregator/master/Eternity.yml",
]

SKIP_WORDS = ("剩余流量", "到期", "官网", "套餐", "重置", "过期", "流量", "订阅", "购买", "客服", "+++")


def http_get(url, timeout=30, headers=None):
    h = {"User-Agent": UA}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def clashshare_sources():
    try:
        html = http_get("https://clashshare.cc/").decode("utf-8", "ignore")
    except Exception as e:
        print("clashshare 首页失败:", e, file=sys.stderr)
        return []
    raw = re.findall(r'href="((?:https://clashshare\.cc)?/free-node/[^"]+\.htm)"', html)
    links = sorted({(u if u.startswith("http") else "https://clashshare.cc" + u) for u in raw})

    def dkey(u):
        m = re.search(r"(\d{4}-\d{2}-\d{2})", u)
        return m.group(1) if m else "0000-00-00"

    links.sort(key=dkey, reverse=True)
    for art_url in links[:5]:
        try:
            art = http_get(art_url).decode("utf-8", "ignore")
        except Exception:
            continue
        urls = re.findall(r"https://node\.clashshare\.cc/uploads/[0-9/\-a-zA-Z_.]+\.yaml", art)
        if urls:
            print(f"clashshare 文章: {art_url} ({len(urls)} 个源)", file=sys.stderr)
            return list(dict.fromkeys(urls))
    return []


def parse_proxies(text):
    try:
        data = yaml.safe_load(text)
    except Exception:
        return []
    if isinstance(data, dict) and isinstance(data.get("proxies"), list):
        return [p for p in data["proxies"] if isinstance(p, dict)]
    return []


def collect():
    all_p = []
    for u in clashshare_sources() + STATIC_SOURCES:
        try:
            text = http_get(u).decode("utf-8", "ignore")
        except Exception as e:
            print("拉取失败", u, e, file=sys.stderr)
            continue
        ps = parse_proxies(text)
        print(f"  {len(ps):5d}  {u}", file=sys.stderr)
        all_p.extend(ps)
    return all_p


KEEP_TYPES = {"ss", "ssr", "vmess", "vless", "trojan", "hysteria", "hysteria2", "tuic", "anytls"}


def _sanitize(p):
    if p.get("type") not in KEEP_TYPES:
        return False
    p.pop("dialer-proxy", None)
    for k, v in list(p.items()):
        if v is None or v == "":
            p.pop(k)
    if p["type"] == "vmess":
        p["cipher"] = p.get("cipher") or "auto"
        p.pop("security", None)
    if not p.get("server") or not p.get("port"):
        return False
    return True


def clean(proxies):
    seen, out, used_names = set(), [], {}
    for p in proxies:
        name = str(p.get("name", ""))
        if not p.get("server") or not p.get("port"):
            continue
        if any(w in name for w in SKIP_WORDS):
            continue
        if p.get("type") in ("http", "socks5", "socks"):
            continue
        try:
            port = int(p["port"])
        except Exception:
            continue
        p["port"] = port
        key = (p.get("type"), str(p["server"]).lower(), port,
               str(p.get("uuid") or p.get("password") or p.get("cipher") or ""))
        if key in seen:
            continue
        if not _sanitize(p):
            continue
        base = str(p.get("name") or "node")
        n = used_names.get(base, 0)
        used_names[base] = n + 1
        if n:
            p["name"] = f"{base}#{n + 1}"
        seen.add(key)
        out.append(p)
    return out


def api(path):
    req = urllib.request.Request(API + path, headers={"Authorization": "Bearer " + SECRET})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def _delay(name, timeout=4000):
    q = urllib.parse.quote(name, safe="")
    u = f"/proxies/{q}/delay?timeout={timeout}&url=" + urllib.parse.quote("http://www.gstatic.com/generate_204", safe="")
    try:
        return int(api(u).get("delay", 0))
    except Exception:
        return 0


def test_delays(proxies, workers=32):
    work = os.path.join(WORK, "_test")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work, exist_ok=True)

    logf = os.path.join(work, "run.log")
    proc = None
    for _attempt in range(200):
        cfg = {"mixed-port": 7899, "allow-lan": False, "mode": "rule", "log-level": "info",
               "external-controller": "127.0.0.1:9090", "secret": SECRET,
               "proxies": proxies,
               "proxy-groups": [{"name": "TEST", "type": "select",
                                 "proxies": [p["name"] for p in proxies]}],
               "rules": ["MATCH,TEST"]}
        with open(os.path.join(work, "config.yaml"), "w", encoding="utf-8") as f:
            yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)
        logf_h = open(logf, "w")
        proc = subprocess.Popen([MIHOMO, "-d", work, "-f", os.path.join(work, "config.yaml")],
                                stdout=logf_h, stderr=logf_h, preexec_fn=os.setsid)
        ok = False
        for _ in range(30):
            time.sleep(0.3)
            if proc.poll() is not None:
                break
            try:
                api("/version")
                ok = True
                break
            except Exception:
                continue
        if ok:
            break
        bad = None
        txt = open(logf, encoding="utf-8", errors="ignore").read()
        m = re.search(r"Parse config error: proxy (\d+)", txt)
        if m:
            bad = int(m.group(1))
        try:
            if proc.poll() is None:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                proc.wait(timeout=5)
        except Exception:
            pass
        # 重名节点：把重名的那条改个名字，不再整体失败
        if "duplicate name" in txt:
            names, used = {}, set()
            for p in proxies:
                base = p["name"]
                if base in used:
                    i = names.get(base, 1)
                    while f"{base}#{i}" in used:
                        i += 1
                    p["name"] = f"{base}#{i}"
                    names[base] = i + 1
                used.add(p["name"])
            continue
        if bad is not None and bad < len(proxies):
            print(f"剔除非法节点 #{bad}: {proxies[bad].get('name')}", file=sys.stderr)
            proxies.pop(bad)
        else:
            print(txt[-400:], file=sys.stderr)
            raise SystemExit("mihomo 启动失败且无法定位非法节点")

    result = {}
    try:
        time.sleep(2)
        names = [p["name"] for p in proxies]
        with ThreadPoolExecutor(max_workers=workers) as ex:
            delays = list(ex.map(_delay, names))
        result = {n: d for n, d in zip(names, delays) if d > 0}
        print(f"实测通 {len(result)}/{len(names)}", file=sys.stderr)
    finally:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except Exception:
            pass
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
    return result


def build(proxies):
    names = [p["name"] for p in proxies]
    return {
        "mixed-port": 7890,
        "allow-lan": False,
        "mode": "rule",
        "log-level": "warning",
        "unified-delay": True,
        "tcp-concurrent": True,
        "proxies": proxies,
        "proxy-groups": [
            {"name": "节点选择", "type": "select", "proxies": ["自动选择"] + names},
            {"name": "自动选择", "type": "url-test", "url": "http://www.gstatic.com/generate_204",
             "interval": 300, "tolerance": 80, "proxies": names},
        ],
        "rules": ["GEOIP,CN,DIRECT", "MATCH,节点选择"],
    }


def main(out="clash/latest.yaml", limit=150):
    raw = collect()
    ps = clean(raw)
    print(f"抓取 {len(raw)} 条，去重后 {len(ps)} 条", file=sys.stderr)
    if not ps:
        raise SystemExit("没抓到节点")

    delays = test_delays(ps)
    alive = [(p, delays[p["name"]]) for p in ps if delays.get(p["name"], 0) > 0]
    alive.sort(key=lambda x: x[1])
    alive = alive[:int(limit)]
    if not alive:
        raise SystemExit("没有测通任何节点")

    final = []
    for i, (p, d) in enumerate(alive, 1):
        p = dict(p)
        p["name"] = f"{i:02d} {p.get('name', '')} [{d}ms]"
        final.append(p)

    cfg = build(final)
    head = (f"# 自动生成 {dt.datetime.now(dt.timezone(dt.timedelta(hours=8))):%Y-%m-%d %H:%M} (UTC+8)\n"
            f"# 全网聚合 {len(ps)} 条 -> 实测可用 {len(final)} 条\n")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(head)
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)
    print(f"已写入 {out}：{len(final)} 个可用节点", file=sys.stderr)


if __name__ == "__main__":
    main(*sys.argv[1:])
