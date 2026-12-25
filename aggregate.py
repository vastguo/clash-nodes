#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全网免费 Clash 节点聚合。

v3 思路：服务端只负责「抓取 + 去重 + 语法校验」，绝不做速度筛选
（海外能连 != 国内能连），测速与选优交给国内客户端/路由器自己做。
clashshare.cc 每天更新，抓最近 3 天的全部 yaml；来源写进 clash/sources.json，
供 lite.yaml/router.yaml 给它留保底配额。
另外会把 manual/nodes.yaml 里的手工节点（名字带 ★）合并进来并排在最前。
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

SOURCE_OF = {}


def http_get(url, timeout=30, headers=None):
    h = {"User-Agent": UA}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def clashshare_sources(days=3):
    """clashshare.cc 每天发布一批节点文件：首页 + sitemap 双通道找最新几天，全部 yaml 都收"""
    links = set()
    try:
        html = http_get("https://clashshare.cc/").decode("utf-8", "ignore")
        links |= {(u if u.startswith("http") else "https://clashshare.cc" + u)
                  for u in re.findall(r'href="((?:https://clashshare\.cc)?/free-node/[^"]+\.htm)"', html)}
    except Exception as e:
        print("clashshare 首页失败:", e, file=sys.stderr)
    try:
        sm = http_get("https://clashshare.cc/sitemap.xml").decode("utf-8", "ignore")
        links |= set(re.findall(r"<loc>(https://clashshare\.cc/free-node/[^<]+\.htm)</loc>", sm))
    except Exception as e:
        print("clashshare sitemap 失败:", e, file=sys.stderr)

    def dkey(u):
        m = re.search(r"(\d{4}-\d{2}-\d{2})", u)
        return m.group(1) if m else "0000-00-00"

    arts = sorted(links, key=dkey, reverse=True)
    seen_days, picked = set(), []
    for a in arts:
        d = dkey(a)
        if d in seen_days:
            continue
        seen_days.add(d)
        picked.append(a)
        if len(picked) >= days:
            break

    out = []
    for art_url in picked:
        try:
            art = http_get(art_url).decode("utf-8", "ignore")
        except Exception:
            continue
        urls = re.findall(r"https://node\.clashshare\.cc/uploads/[0-9/\-a-zA-Z_.]+\.yaml", art)
        if urls:
            print(f"clashshare 文章 {dkey(art_url)}: {len(urls)} 个源", file=sys.stderr)
            out.extend(urls)
    return list(dict.fromkeys(out))


def parse_proxies(text):
    try:
        data = yaml.safe_load(text)
    except Exception:
        return []
    if isinstance(data, dict) and isinstance(data.get("proxies"), list):
        return [p for p in data["proxies"] if isinstance(p, dict)]
    return []


def load_manual():
    """手工维护的节点（小火箭/单个分享链接转过来的），优先保留"""
    p = os.path.join(WORK, "manual", "nodes.yaml")
    if not os.path.exists(p):
        return []
    try:
        data = yaml.safe_load(open(p, encoding="utf-8")) or {}
        ps = [x for x in (data.get("proxies") or []) if isinstance(x, dict)]
        print(f"手工节点 {len(ps)} 条", file=sys.stderr)
        return ps
    except Exception as e:
        print("手工节点读取失败:", e, file=sys.stderr)
        return []


def _ident(p):
    return (p.get("type"), str(p.get("server", "")).lower(), p.get("port"))


def collect():
    all_p = load_manual()
    for u in clashshare_sources() + STATIC_SOURCES:
        try:
            text = http_get(u).decode("utf-8", "ignore")
        except Exception as e:
            print("拉取失败", u, e, file=sys.stderr)
            continue
        ps = parse_proxies(text)
        if "clashshare.cc/uploads" in u:
            for p in ps:
                SOURCE_OF[_ident(p)] = "clashshare"
        print(f"  {len(ps):5d}  {u}", file=sys.stderr)
        all_p.extend(ps)
    return all_p


# 只保留旧版 mihomo 内核（含 FlClash 内置内核）能识别的协议。
# anytls 需 mihomo 1.19+，hysteria(v1) 从来不被 mihomo 支持；只要混进一条，
# 整份配置就 factory 失败，客户端表现为「订阅里一个节点都没有」。
KEEP_TYPES = {"ss", "ssr", "vmess", "vless", "trojan", "hysteria2", "tuic"}
# 兼容性最强的一批，给 FlClash / 手机端用
SAFE_TYPES = {"ss", "vmess", "trojan", "vless", "hysteria2"}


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


def start_mihomo(proxies):
    """只做语法/合法性校验：非法节点剔除后重试，保证下发配置能被客户端加载"""
    work = os.path.join(WORK, "_test")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work, exist_ok=True)
    logf = os.path.join(work, "run.log")
    proc = None
    for _attempt in range(400):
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
        for _ in range(40):
            time.sleep(0.25)
            if proc.poll() is not None:
                break
            try:
                api("/version")
                ok = True
                break
            except Exception:
                continue
        if ok:
            return proc
        txt = open(logf, encoding="utf-8", errors="ignore").read()
        try:
            if proc.poll() is None:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                proc.wait(timeout=5)
        except Exception:
            pass
        if "duplicate name" in txt:
            used = set()
            for p in proxies:
                base = p["name"]
                i = 2
                while p["name"] in used:
                    p["name"] = f"{base}#{i}"
                    i += 1
                used.add(p["name"])
            continue
        m = re.search(r"Parse config error: proxy (\d+)", txt)
        if m and int(m.group(1)) < len(proxies):
            bad = int(m.group(1))
            print(f"剔除非法节点 #{bad}: {proxies[bad].get('name')}", file=sys.stderr)
            proxies.pop(bad)
            continue
        print(txt[-500:], file=sys.stderr)
        raise SystemExit("mihomo 启动失败且无法定位非法节点")
    raise SystemExit("校验重试次数耗尽")


def stop_mihomo(proc):
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except Exception:
        return
    try:
        proc.wait(timeout=10)
    except Exception:
        proc.kill()


def _priority(p):
    """手工节点永远最前；其余拉封锁类型优先"""
    name = str(p.get("name") or "")
    if name.startswith("★"):
        return -1
    t = p.get("type")
    txt = json.dumps(p, ensure_ascii=False).lower()
    if t in ("trojan", "hysteria2", "tuic"):
        return 0
    if "reality" in txt:
        return 1
    if '"tls": true' in txt or "ws-opts" in txt or "grpc-opts" in txt or "h2-opts" in txt:
        return 2
    if t in ("vmess", "vless"):
        return 3
    return 4


def build(proxies):
    names = [p["name"] for p in proxies]
    return {
        "mixed-port": 7890,
        "allow-lan": False,
        "mode": "rule",
        "log-level": "warning",
        "unified-delay": True,
        "tcp-concurrent": True,
        "dns": {"enable": True, "ipv6": False, "enhanced-mode": "fake-ip",
                "nameserver": ["223.5.5.5", "119.29.29.29"], "fallback": ["8.8.8.8", "1.1.1.1"]},
        "proxies": proxies,
        "proxy-groups": [
            {"name": "节点选择", "type": "select", "proxies": ["自动选择"] + names},
            {"name": "自动选择", "type": "url-test", "url": "http://www.gstatic.com/generate_204",
             "interval": 120, "tolerance": 50, "lazy": False, "proxies": names},
        ],
        "rules": ["GEOIP,CN,DIRECT", "MATCH,节点选择"],
    }


def main(out="clash/latest.yaml", limit=2000, do_test="0"):
    raw = collect()
    ps = clean(raw)
    print(f"抓取 {len(raw)} 条，去重后 {len(ps)} 条", file=sys.stderr)
    if not ps:
        raise SystemExit("没抓到节点")

    probe_only = str(do_test) != "1"
    proc = start_mihomo(ps)
    try:
        print(f"语法校验通过，剩 {len(ps)} 条", file=sys.stderr)
        delays = {}
        if not probe_only:
            time.sleep(2)
            names = [p["name"] for p in ps]
            with ThreadPoolExecutor(max_workers=32) as ex:
                d = list(ex.map(_delay, names))
            delays = {n: v for n, v in zip(names, d) if v > 0}
            print(f"实测通 {len(delays)}/{len(names)}", file=sys.stderr)
    finally:
        stop_mihomo(proc)

    if probe_only:
        ps.sort(key=_priority)
        sel = ps[:int(limit)]
        note = f"全量输出 {len(sel)} 条（未按海外视角筛选，请在手机端测速挑选）"
    else:
        alive = [(p, delays[p["name"]]) for p in ps if delays.get(p["name"], 0) > 0]
        alive.sort(key=lambda x: x[1])
        alive = alive[:int(limit)]
        if not alive:
            raise SystemExit("没有测通任何节点")
        sel = [p for p, _ in alive]
        note = f"实测可用 {len(sel)} 条"
        for i, (p, dl) in enumerate(alive, 1):
            p["name"] = f"{i:02d} {p.get('name', '')} [{dl}ms]"

    cfg = build(sel)
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))
    head = (f"# 自动生成 {now:%Y-%m-%d %H:%M} (UTC+8)\n"
            f"# 聚合 {len(ps)} 条 -> {note}\n")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(head)
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)
    cs = [p["name"] for p in sel if SOURCE_OF.get(_ident(p)) == "clashshare"]
    with open(os.path.join(os.path.dirname(os.path.abspath(out)), "sources.json"), "w", encoding="utf-8") as f:
        json.dump({"clashshare": cs}, f, ensure_ascii=False, indent=1)
    print(f"已写入 {out}：{len(sel)} 个节点，其中 clashshare 来源 {len(cs)} 条", file=sys.stderr)


if __name__ == "__main__":
    main(*sys.argv[1:])
