#!/usr/bin/env python3
"""每天从 edpsfna4k 的 edgetunnel 订阅里筛选日本节点并实测，生成 jp-daily.yaml。"""
import os
import sys
import io
import re
import json
import time
import tempfile
import shutil
import subprocess
import urllib.request
import urllib.parse
import datetime

import yaml

SUB_URL = os.environ.get("EDPSF_SUB_URL", "").strip()
if not SUB_URL:
    sys.exit("EDPSF_SUB_URL is not set")
OUT_YAML = os.environ.get("OUT_YAML", "jp-daily.yaml")
REPORT_MD = os.environ.get("REPORT_MD", "jp-daily-report.md")
MIHOMO_BIN = os.environ.get("MIHOMO_BIN", "").strip()
JP_RE = re.compile(r"JP|Japan|日本|东京|大阪|Tokyo|Osaka|🇯🇵", re.I)
MIXED_PORT = 17899
CTRL_PORT = 19099
SECRET = "t"

DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
PROXY_URL = f"http://127.0.0.1:{MIXED_PORT}"


def fetch_url(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with DIRECT_OPENER.open(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def ctrl(path, method="GET", body=None, timeout=25):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"http://127.0.0.1:{CTRL_PORT}{path}",
        data=data,
        headers={"Authorization": f"Bearer {SECRET}", "Content-Type": "application/json"},
        method=method,
    )
    with DIRECT_OPENER.open(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", "replace")
        try:
            return json.loads(raw)
        except Exception:
            return raw


def proxy_key(p):
    ws = p.get("ws-opts") or {}
    return (p.get("type"), p.get("server"), p.get("port"), ws.get("path"), p.get("uuid"), p.get("password"))


def ensure_mihomo(workdir):
    if MIHOMO_BIN:
        return MIHOMO_BIN
    dest = os.path.join(workdir, "mihomo")
    if os.path.exists(dest):
        return dest
    rel = json.loads(fetch_url("https://api.github.com/repos/MetaCubeX/mihomo/releases/latest"))
    asset = None
    for a in rel.get("assets", []):
        n = a["name"]
        if "linux-amd64-compatible" in n and (n.endswith(".gz") or n.endswith(".zip")):
            asset = a
            break
    if not asset:
        sys.exit("mihomo release asset not found")
    data = DIRECT_OPENER.open(urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": "curl/8"}), timeout=120).read()
    if asset["name"].endswith(".zip"):
        import zipfile
        z = zipfile.ZipFile(io.BytesIO(data))
        name = next(n for n in z.namelist() if n.endswith("mihomo") or n.endswith("/mihomo"))
        open(dest, "wb").write(z.read(name))
    else:
        import gzip
        open(dest, "wb").write(gzip.decompress(data))
    os.chmod(dest, 0o755)
    return dest


def test_nodes(candidates, workdir):
    out = {}
    if not candidates:
        return out
    test_cfg = {
        "mixed-port": MIXED_PORT,
        "allow-lan": False,
        "mode": "rule",
        "log-level": "warning",
        "external-controller": f"127.0.0.1:{CTRL_PORT}",
        "secret": SECRET,
        "dns": {
            "enable": True,
            "enhanced-mode": "fake-ip",
            "nameserver": ["1.1.1.1", "8.8.8.8"],
            "default-nameserver": ["1.1.1.1", "8.8.8.8"],
        },
        "proxies": candidates,
        "proxy-groups": [{"name": "TEST", "type": "select", "proxies": [p["name"] for p in candidates]}],
        "rules": ["MATCH,TEST"],
    }
    cfg_path = os.path.join(workdir, "test.yaml")
    with open(cfg_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(test_cfg, f, allow_unicode=True, sort_keys=False)
    binary = ensure_mihomo(workdir)
    log = open(os.path.join(workdir, "mihomo.log"), "w", encoding="utf-8")
    proc = subprocess.Popen([binary, "-d", workdir, "-f", cfg_path], stdout=log, stderr=subprocess.STDOUT)
    try:
        for _ in range(120):
            try:
                ctrl("/proxies")
                break
            except Exception:
                time.sleep(0.5)
        else:
            raise RuntimeError("mihomo controller not ready")
        for p in candidates:
            name = p["name"]
            r = {"delay": None, "ip": None, "org": None, "fraud": None, "res": None, "country": None, "speed_kbps": 0, "err": None}
            q = urllib.parse.urlencode({"url": "https://www.gstatic.com/generate_204", "timeout": 8000})
            try:
                res = ctrl("/proxies/%s/delay?%s" % (urllib.parse.quote(name, safe=""), q), timeout=20)
                r["delay"] = res.get("delay") if isinstance(res, dict) else None
            except Exception as e:
                r["err"] = "delay: " + str(e)[:80]
            if not r["delay"]:
                out[name] = r
                print(name, "DEAD", r["err"], flush=True)
                continue
            try:
                ctrl("/proxies/TEST", "PUT", {"name": name})
            except Exception as e:
                r["err"] = "select: " + str(e)[:60]
                out[name] = r
                print(name, "SELECT-FAIL", flush=True)
                continue
            ph = urllib.request.ProxyHandler({"http": PROXY_URL, "https": PROXY_URL})
            po = urllib.request.build_opener(ph)
            try:
                with po.open(urllib.request.Request("https://my.ippure.com/v1/info", headers={"User-Agent": "Mozilla/5.0"}), timeout=20) as resp:
                    j = json.loads(resp.read().decode("utf-8", "replace"))
                    r["ip"] = j.get("ip")
                    r["org"] = j.get("asOrganization")
                    r["fraud"] = j.get("fraudScore")
                    r["res"] = j.get("isResidential")
                    r["country"] = j.get("countryCode")
            except Exception as e:
                r["err"] = "ip: " + str(e)[:60]
            try:
                t0 = time.time()
                total = 0
                with po.open(urllib.request.Request("https://speed.cloudflare.com/__down?bytes=1000000", headers={"User-Agent": "Mozilla/5.0"}), timeout=25) as resp:
                    while True:
                        b = resp.read(65536)
                        if not b:
                            break
                        total += len(b)
                dt = time.time() - t0
                r["speed_kbps"] = round(total / 1024 / dt, 1) if dt else 0
            except Exception as e:
                r["err"] = (r["err"] or "") + " speed: " + str(e)[:50]
            out[name] = r
            print(name, r, flush=True)
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        log.close()
    return out


def main():
    raw = fetch_url(SUB_URL)
    d = yaml.safe_load(raw)
    all_proxies = d.get("proxies") or []
    seen = set()
    candidates = []
    for p in all_proxies:
        if not JP_RE.search(str(p.get("name", ""))):
            continue
        k = proxy_key(p)
        if k in seen:
            continue
        seen.add(k)
        candidates.append(p)
    print("total proxies:", len(all_proxies), "JP candidates:", len(candidates), flush=True)
    if not candidates:
        sys.exit("no Japan candidates")
    workdir = tempfile.mkdtemp(prefix="jp-daily-")
    try:
        results = test_nodes(candidates, workdir)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    alive = [p for p in candidates if results[p["name"]]["delay"]]
    if not alive:
        sys.exit("no alive Japan nodes")
    def is_clean(n):
        f = results[n]["fraud"]
        return f is not None and f <= 30
    def is_res(n):
        return results[n]["res"] is True
    def speed(n):
        return results[n]["speed_kbps"] or 0
    def delay(n):
        return results[n]["delay"] or 99999
    clean = [p for p in alive if is_clean(p["name"])]
    recommend = sorted([p for p in clean if is_res(p["name"])], key=lambda p: (-speed(p["name"]), delay(p["name"])))
    if len(recommend) < 5:
        rest = [p for p in clean if p not in recommend]
        recommend += sorted(rest, key=lambda p: (-speed(p["name"]), delay(p["name"])))
    recommend = recommend[:8]
    if not recommend:
        recommend = sorted(alive, key=lambda p: (delay(p["name"]), -speed(p["name"])))[:8]
    clean_names = [p["name"] for p in clean] or [p["name"] for p in recommend]
    fast = sorted(alive, key=lambda p: (-speed(p["name"]), delay(p["name"])))[:8]
    names = [p["name"] for p in alive]
    groups = [
        {"name": "JP-Select", "type": "select", "proxies": ["JP-推荐-Auto", "JP-纯净-Auto", "JP-快速-Auto", "JP-全部-Auto", "DIRECT"] + names},
        {"name": "JP-推荐-Auto", "type": "url-test", "url": "https://www.gstatic.com/generate_204", "interval": 300, "tolerance": 50, "proxies": [p["name"] for p in recommend]},
        {"name": "JP-纯净-Auto", "type": "url-test", "url": "https://www.gstatic.com/generate_204", "interval": 300, "tolerance": 50, "proxies": clean_names},
        {"name": "JP-快速-Auto", "type": "url-test", "url": "https://www.gstatic.com/generate_204", "interval": 300, "tolerance": 50, "proxies": [p["name"] for p in fast]},
        {"name": "JP-全部-Auto", "type": "url-test", "url": "https://www.gstatic.com/generate_204", "interval": 300, "tolerance": 50, "proxies": names},
        {"name": "全球直连", "type": "select", "proxies": ["DIRECT"]},
        {"name": "全球拦截", "type": "select", "proxies": ["REJECT"]},
        {"name": "漏网之鱼", "type": "select", "proxies": ["JP-Select", "DIRECT"]},
    ]
    today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    header = (
        f"# 日本每日精选（{today} 北京时间更新，共 {len(alive)} 个实测可用节点）\n"
        f"# 来源：edpsfna4k 的 edgetunnel 订阅（日本候选 {len(candidates)} 个），每日自动实测\n"
        f"# 分组：JP-推荐-Auto=干净家宽里最快的；JP-纯净-Auto=fraud<=30；JP-快速-Auto=带宽最高；JP-全部-Auto=全部可用\n"
    )
    cfg = {
        "mixed-port": 7890,
        "allow-lan": False,
        "mode": "rule",
        "log-level": "info",
        "dns": {
            "enable": True,
            "ipv6": False,
            "enhanced-mode": "fake-ip",
            "fake-ip-range": "198.18.0.1/16",
            "fake-ip-filter": ["*.lan", "*.local", "+.msftconnecttest.com", "+.msftncsi.com"],
            "default-nameserver": ["223.5.5.5", "119.29.29.29"],
            "nameserver": ["https://dns.alidns.com/dns-query", "https://doh.pub/dns-query"],
            "proxy-server-nameserver": ["https://dns.alidns.com/dns-query", "https://doh.pub/dns-query"],
        },
        "proxies": alive,
        "proxy-groups": groups,
        "rules": ["DOMAIN-SUFFIX,local,全球直连", "IP-CIDR,127.0.0.0/8,全球直连", "IP-CIDR,192.168.0.0/16,全球直连", "IP-CIDR,10.0.0.0/8,全球直连", "IP-CIDR,172.16.0.0/12,全球直连", "GEOIP,CN,全球直连", "MATCH,JP-Select"],
    }
    with open(OUT_YAML, "w", encoding="utf-8") as f:
        f.write(header)
        f.write(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))
    lines = [
        f"# 日本节点每日实测报告（{today} 北京时间）",
        "",
        f"- 订阅总节点：{len(all_proxies)}，日本候选：{len(candidates)}，实测可用：{len(alive)}，干净（fraud<=30）：{len(clean)}",
        f"- 推荐组（JP-推荐-Auto）：{', '.join(p['name'] for p in recommend)}",
        "",
        "| 节点 | 出口IP | ISP | fraud | 家宽 | 延迟(ms) | 速度(KB/s) |",
        "|---|---|---|---|---|---|---|",
    ]
    for p in sorted(alive, key=lambda p: (delay(p["name"]))):
        n = p["name"]
        r = results[n]
        lines.append(f"| {n} | {r['ip'] or '-'} | {r['org'] or '-'} | {r['fraud'] if r['fraud'] is not None else '-'} | {r['res']} | {r['delay']} | {r['speed_kbps']} |")
    dead = [p["name"] for p in candidates if not results[p["name"]]["delay"]]
    if dead:
        lines += ["", "未通过/超时的节点：" + ", ".join(dead)]
    lines += ["", "说明：延迟/速度为 GitHub Actions 运行环境实测，仅作相对参考；出口 IP 与 fraud 与登录地区无关。"]
    with open(REPORT_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("wrote", OUT_YAML, "alive", len(alive), "recommend", [p["name"] for p in recommend], flush=True)


if __name__ == "__main__":
    main()
