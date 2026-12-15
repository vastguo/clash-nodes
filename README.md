# clash-nodes

每天自动聚合全网公开免费节点，用 mihomo 内核做**真实代理测速**（HTTP 204 探测，不是 ping），只保留能跑通的节点。

## 订阅地址

```
https://raw.githubusercontent.com/vastguo/clash-nodes/main/clash/latest.yaml
```

国内更快的 CDN 镜像：

```
https://cdn.jsdelivr.net/gh/vastguo/clash-nodes@main/clash/latest.yaml
```

## 用法

1. FlClash → 配置 → `+` → URL → 粘贴上面的地址
2. 保存后点这条配置启用
3. 在配置的「自动更新」里设置间隔（建议 6 小时），之后每天自动拉新节点

## 数据来源

- clashshare.cc（每日文章里的 yaml）
- GitHub 日更仓库：ermaozi / NoMoreWalls / ripaojiedian / AutoMergePublicNodes / anaer.Sub / ts-sf.fly / Barabama / ShadowsocksAggregator

## 说明

- 每天 06:00 (UTC+8) 自动跑一次，也可手动触发 workflow
- 只保留 ss / vmess / vless / trojan / hysteria2 / tuic / anytls，剔除明文 http/socks5
- 输出按实测延迟排序，最多 150 条
- 公共免费节点随时失效，仅供临时使用
