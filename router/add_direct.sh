#!/bin/sh
# 把阿里系（1688/阿里巴巴/淘宝/支付宝等）站点加进本地直连白名单，并立即注入生效
# 用法（路由器上）：sh /tmp/add_direct.sh

WHITE=/etc/mihomo/direct_extra.txt
touch "$WHITE"

for d in \
  1688.com alibaba.com alibaba-inc.com aliexpress.com alibabausercontent.com \
  alikunlun.com alikunlun.net alimama.com tanx.com cainiao.com \
  alipayobjects.com aliyuncs.com dingtalk.com amap.com autonavi.com goofish.com \
  alicdn.com aliyun.com alipay.com taobao.com tmall.com mmstat.com
do
  grep -qxF "$d" "$WHITE" 2>/dev/null || echo "$d" >> "$WHITE"
done

# 白名单上限 300 条，保留最新的
tail -n 300 "$WHITE" > "$WHITE.tmp" && mv "$WHITE.tmp" "$WHITE"

echo "当前白名单 $(grep -vc '^$' "$WHITE") 条"
sh /etc/mihomo/ensure_whitelist.sh
echo "--- 注入结果抽查 ---"
grep -n -A3 '本地直连白名单' /etc/mihomo/config.yaml | head -6
