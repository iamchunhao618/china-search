# 工具选择与调用

随包 Python 用于已封装的稳定能力，OpenCLI/已授权浏览器用于站内动态页面，宿主网页工具用于可检索的公开来源。优先当前已连接且能完成任务的专用工具，不为一次查询自动安装新服务。以下 OpenCLI 参数以本机2.0.2帮助为依据，换版本先运行相应 `--help`。

## 能力地图

| 任务 | 优先入口 | 需要进一步核实 |
| --- | --- | --- |
| 点评城市商家搜索/详情 | 随包 `search --platform dianping --city` / `fetch` | 逐条评价另在可见页面读，评分和评价数不是评论内容 |
| 小红书近期发现/正文 | 本机 OpenCLI `xiaohongshu search` / `note`，或已授权浏览器 | 发布日期、排序是否实际生效，图文中的图片信息 |
| 携程机票/火车/酒店 | 本机 OpenCLI `ctrip` 对应只读命令或页面 | 适用日期、产品条件、库存和总价；随包Python未封装票价 |
| 携程游记正文 | 随包 `fetch` | 体验日期与当前产品规则不同 |
| 景点/门票 | `ctrip attraction`发现 → 浏览器读具体产品页 | 列表评分不等于门票价格与库存 |
| 高德地点/附近/路线 | 随包 `search --platform amap` / `route`，或已连接的官方地图工具 | Key/覆盖区域、同名地点、交通方式和时间口径 |
| B站搜索/简介 | OpenCLI `bilibili search` → 随包 `fetch` | 默认没有字幕，也没有观看视频 |

`doctor` 只做本机检查；确实要使用OpenCLI且连接情况未知时，再运行 `opencli doctor`。在Edge或Chrome的用户授权profile使用Browser Bridge；缺连接时说明具体缺项。不要导出会话。Python的 `search --provider native` / `plan` 返回交接计划，Agent还需实际搜索。

## 小红书：最新发现和页面回退

```powershell
opencli xiaohongshu search '合肥 新店 聚餐' --sort latest --publish-time half-year --limit 8 --trace off -f json
opencli xiaohongshu note '从实际结果取得的完整笔记URL' --trace off -f json
```

`half-year` 是平台筛选范围，不等于近30天；读取结果日期后再按场景筛选。没有近期结果要说明扩窗，不能把综合排序改称最新。

实测曾遇新版页面导致 `search_input_not_available`。这是搜索框适配失败，不等于登录失效：

1. 用独立会话打开原站，再用 `state` 观察当前页面；若遇登录、验证或拒绝就停止该路径。
2. 从当前观察找到真正可见的搜索框，可能是 `input` 或 `textarea`。使用 `fill` 和 `keys Enter` 搜索，再检查结果页标题和关键词。不要盲目重试固定选择器；以前出现过的 `#search-input-in-feeds` 只能作为线索。
3. 核实“笔记”结果及排序/日期筛选是否生效，用 `extract` 读取结果，从真实链接进入详情。`note` 可能需要结果链接上的访问参数，限当前读取使用；公开输出用规范链接和标题，不复制参数日志。
4. 只读当前需要的少量笔记，结束后关闭或释放自己创建的会话。页面回退成功不等于内置适配命令已修复。

```powershell
opencli browser open 'https://www.xiaohongshu.com/' --session china-search-task --window background
opencli browser state --session china-search-task
```

后续动作依照实际 `state` 与本机 `browser fill/keys/extract --help`，不是照抄旧页面索引。宿主网页搜索查不到小红书笔记时，可尝试已授权站内页面；不要用无关站点摘要伪装成小红书笔记。

## 携程：具体日期与条件

下面都是参数模板，替换为本次已确定的日期、代码和ID；不要复制示例当作真实搜索结果。

```text
opencli ctrip search 目的地 --trace off -f json
opencli ctrip flight-round 出发IATA 到达IATA --depart YYYY-MM-DD --return YYYY-MM-DD --limit 5 --trace off -f json
opencli ctrip train 出发站 到达站 --date YYYY-MM-DD --limit 5 --trace off -f json
opencli ctrip hotel-search 携程城市ID --checkin YYYY-MM-DD --checkout YYYY-MM-DD --limit 5 --trace off -f json
opencli ctrip hotel 酒店ID --trace off -f json
opencli ctrip attraction 携程城市ID --limit 5 --trace off -f json
```

`ctrip search` 只是目的地/地点联想；不是游记正文或票价。`attraction` 只是景点列表；没有日期、票种和可订条件不能当门票报价。若命令仅返回起价，进入页面核目标产品；入口可用不等于所有房型、交通方式或目的地都已在线验收。

## 高德与视频

地图先从已核实地点取GCJ-02坐标，再查询关键路段：

```text
<技能入口> route --origin 经度,纬度 --destination 经度,纬度 --mode walking
<技能入口> route --origin 经度,纬度 --destination 经度,纬度 --mode transit --city 合肥 --date YYYY-MM-DD --time HH:MM
opencli bilibili search '目的地 历史 介绍' --limit 5 --trace off -f json
```

高德参数与预计时间限制见 [地图接口说明](../docs/amap.md)，字段契约见 [CLI契约](../docs/cli-contract.md)。官方路线接口需要 `AMAP_API_KEY`；公交的城市不是携程城市ID。跨平台来源可用 `ingest` 整理，当前程序不自动执行实体合并或排名。
