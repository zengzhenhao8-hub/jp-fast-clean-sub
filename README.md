# 日本专用订阅（自动维护）

每 3 小时从 `edpsfna4k` 的 edgetunnel 订阅抓取日本节点，逐个实测（延迟 / 出口 IP / IPPure fraud / 家宽 / 1MB 速度 / 3 轮稳定性），筛选后自动发布：

- Clash / mihomo：`https://cdn.jsdelivr.net/gh/zengzhenhao8-hub/jp-fast-clean-sub@main/jp-daily.yaml`
- 备用 raw：`https://raw.githubusercontent.com/zengzhenhao8-hub/jp-fast-clean-sub/main/jp-daily.yaml`
- 实测报告：`https://cdn.jsdelivr.net/gh/zengzhenhao8-hub/jp-fast-clean-sub@main/jp-daily-report.md`

## 分组

- `JP-Select`：总选择，默认指向 `JP-稳定-Auto`
- `JP-稳定-Auto`（fallback）：3 轮全部通过 + fraud<=30 + 家宽优先，按 fraud、速度排序；健康检查 60 秒，当前节点失效才切换
- `JP-推荐-Auto`（fallback）：干净家宽（多轮稳定优先）
- `JP-纯净-Auto`（url-test）：fraud<=30 的节点
- `JP-快速-Auto`（url-test）：速度最高的 8 个
- `JP-全部-Auto`（url-test）：所有实测可用节点

## 说明

- GitHub Actions 运行环境在海外，延迟/速度只作相对参考；出口 IP 与 fraud 与登录地区无关。
- 源订阅更新频繁（节点名字/带宽标签会变），所以每 3 小时刷新一次。
- 源订阅地址保存在仓库 Secret `EDPSF_SUB_URL`。
