#!/bin/sh
# 一键部署：每日记录路由器访问的域名，国内域名自动进直连白名单（不走代理）
# 用法（在路由器上）：
#   wget -O /tmp/i.sh https://gh-proxy.com/https://raw.githubusercontent.com/vastguo/clash-nodes/main/router/install_dnslog.sh
#   sh /tmp/i.sh

cat > /etc/mihomo/collect_dns.sh <<'SCRIPT1'
#!/bin/sh
WHITE=/etc/mihomo/direct_extra.txt
CN=/etc/mihomo/cn.yaml
RANGES=/tmp/cn_ranges.txt
DIR=/etc/mihomo/dnslog
DAY=$(date +%Y%m%d)
TMP=/tmp/dnscollect_$DAY
mkdir -p "$DIR"

logread 2>/dev/null \
  | sed -n 's/.*dnsmasq\[[0-9]*\]: query\[[A-Za-z0-9]*\] \([^ ]*\) from .*/\1/p' \
  | sed 's/\.$//' \
  | grep -E '^[A-Za-z0-9._-]+\.[A-Za-z]{2,}$' \
  | sort -u > "$TMP.domains"

if [ ! -s "$TMP.domains" ]; then
  echo "$(date '+%F %T') 没有采集到查询记录（检查 logqueries 是否开启、日志是否已滚动）" > "$DIR/$DAY.txt"
  rm -f "$TMP".*
  exit 0
fi

sed -n 's/^[[:space:]]*-[[:space:]]*//p' "$CN" 2>/dev/null | grep '/' > "$RANGES"
[ -s "$RANGES" ] || { echo "缺少 $CN，无法判定国内 IP" > "$DIR/$DAY.txt"; rm -f "$TMP".*; exit 1; }

: > "$TMP.resolved"
while read -r d; do
  ip=$(nslookup "$d" 223.5.5.5 2>/dev/null | awk '/Address [0-9]+:/{print $3; exit}')
  [ -n "$ip" ] && echo "$d $ip" >> "$TMP.resolved"
done < "$TMP.domains"

awk -v ranges="$RANGES" '
function toint(s,  p) { split(s, p, "."); return p[1]*16777216 + p[2]*65536 + p[3]*256 + p[4] }
BEGIN {
  while ((getline line < ranges) > 0) {
    split(line, a, "/")
    if (a[2] == "") continue
    base = toint(a[1]); bits = a[2] + 0
    n++
    lo[n] = base; hi[n] = base + 2 ^ (32 - bits) - 1
  }
}
{
  ip = toint($2); tag = "OUT"
  for (i = 1; i <= n; i++) if (ip >= lo[i] && ip <= hi[i]) { tag = "CN"; break }
  print $1, tag
}' "$TMP.resolved" > "$TMP.tagged"

CNCNT=$(grep -c ' CN$' "$TMP.tagged" 2>/dev/null)
OUTC=$(grep -c ' OUT$' "$TMP.tagged" 2>/dev/null)
[ -z "$CNCNT" ] && CNCNT=0
[ -z "$OUTC" ] && OUTC=0

touch "$WHITE"
awk '$2 == "CN" { print $1 }' "$TMP.tagged" | sort -u > "$TMP.cn"
awk '!seen[$0]++' "$WHITE" "$TMP.cn" 2>/dev/null | grep -v '^$' | tail -n 300 > "$TMP.white"
cat "$TMP.white" > "$WHITE"

{
  echo "# $(date '+%F %T') 域名访问汇总"
  echo "国内 CN：$CNCNT 个    国外 OUT：$OUTC 个"
  echo ""
  echo "== 国内（已进直连白名单）=="
  awk '$2 == "CN" { print $1 }' "$TMP.tagged" | sort | head -100
  echo ""
  echo "== 国外（走代理）=="
  awk '$2 == "OUT" { print $1 }' "$TMP.tagged" | sort | head -100
  echo ""
  echo "白名单当前条数：$(grep -vc '^$' "$WHITE")"
} > "$DIR/$DAY.txt"

rm -f "$TMP".*
echo "$(date '+%F %T') 采集完成：CN=$CNCNT OUT=$OUTC 白名单=$(grep -vc '^$' "$WHITE") 条"
SCRIPT1

cat > /etc/mihomo/ensure_whitelist.sh <<'SCRIPT2'
#!/bin/sh
WHITE=/etc/mihomo/direct_extra.txt
CONF=/etc/mihomo/config.yaml
CORE=/tmp/mihomo
MARK='# --- 本地直连白名单（自动维护，勿手改）---'
TMP=/tmp/wl_$$

[ -s "$WHITE" ] || { echo "白名单为空，跳过"; exit 0; }
[ -f "$CONF" ] || { echo "缺少 $CONF"; exit 1; }

awk -v mark="$MARK" '
$0 == mark { skip = 1; next }
skip == 1 && $0 ~ /^- DOMAIN-SUFFIX,.*,DIRECT$/ { next }
{ skip = 0; print }
' "$CONF" > "$TMP.clean"

awk -v wl="$WHITE" -v mark="$MARK" '
BEGIN { while ((getline d < wl) > 0) if (d != "") dns[++n] = d }
{
  if (!done && $0 ~ /^- MATCH,/) {
    print mark
    for (i = 1; i <= n; i++) print "- DOMAIN-SUFFIX," dns[i] ",DIRECT"
    done = 1
  }
  print
}
END {
  if (!done && n > 0) {
    print mark
    for (i = 1; i <= n; i++) print "- DOMAIN-SUFFIX," dns[i] ",DIRECT"
  }
}' "$TMP.clean" > "$TMP.new"

if cmp -s "$CONF" "$TMP.new"; then
  echo "白名单已是最新（$(grep -vc '^$' "$WHITE") 条），未改动"
  rm -f "$TMP".*
  exit 0
fi

cp "$CONF" "$TMP.bak"
if "$CORE" -d /tmp -t -f "$TMP.new" > "$TMP.log" 2>&1; then
  cp "$TMP.new" "$CONF"
  /etc/init.d/mihomo restart
  echo "白名单已注入（$(grep -vc '^$' "$WHITE") 条）并重启内核"
else
  cp "$TMP.bak" "$CONF"
  echo "注入后配置校验失败，已回滚"
  tail -3 "$TMP.log"
  rm -f "$TMP".*
  exit 1
fi
rm -f "$TMP".*
SCRIPT2

chmod +x /etc/mihomo/collect_dns.sh /etc/mihomo/ensure_whitelist.sh
mkdir -p /etc/mihomo/dnslog

uci set dhcp.@dnsmasq[0].logqueries='1'
uci set system.@system[0].log_size='1024'
uci commit dhcp
uci commit system
/etc/init.d/dnsmasq restart
/etc/init.d/log restart 2>/dev/null

CRON=/etc/crontabs/root
mkdir -p /etc/crontabs
touch "$CRON"
grep -q collect_dns.sh "$CRON" 2>/dev/null || echo "10 3,15 * * * /etc/mihomo/collect_dns.sh >/dev/null 2>&1" >> "$CRON"
grep -q ensure_whitelist.sh "$CRON" 2>/dev/null || echo "40 2,8,14,20 * * * /etc/mihomo/ensure_whitelist.sh >/dev/null 2>&1" >> "$CRON"
/etc/init.d/cron restart

echo "部署完成："
echo "  - 每天 03:10 / 15:10 采集域名，国内域名写进 /etc/mihomo/direct_extra.txt"
echo "  - 每次订阅更新（:30）后 40 分把白名单注入配置并重启内核"
echo "  - 每日明细在 /etc/mihomo/dnslog/日期.txt"
crontab -l 2>/dev/null | grep -E 'collect_dns|ensure_whitelist'
