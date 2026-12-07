# 埋点数据收集清单（Tracking Data Collection Inventory）

适用端：微信小程序会员端（S3-MINI）与后台埋点 SDK（本仓库 `trackingsdk`）。
编制依据：本单需求「SDK 侧埋点隐私合规」；本文件供小程序隐私保护指引引用，
隐私保护指引中的「收集的信息」「用途」「保存期限」「是否关联身份」四栏与本表逐行一致。

## 1. 通用规则

1. 上报前 SDK 统一执行敏感值过滤：手机号、证件号、邮箱、银行卡号四种格式一律替换为占位符，
   详见 `trackingsdk/filtering.py`；服务端 `server/api.py` 在落库前再过滤一次。
2. SDK 不调用任何获取设备唯一标识的接口（无 IMEI / IDFA / IDFV / OAID / MAC / Android ID），
   静态检查见 `scripts/check_forbidden_device_id.py`。
3. 匿名追踪号 `anon_track_id` 由客户端本地生成的随机值，与设备、微信号无关。
4. 关联身份的事件在 `track_event_raw` 中带 `contact_id`；会员注销后异步任务把该联系人的
   `contact_id` 置空、删除 `track_identity_link`、匿名化汇总表并写操作日志。
5. 全表不含设备唯一标识列；不接入任何第三方分析 SDK（`scripts/check_no_analytics_sdk.py`）。

## 2. 事件清单（共 13 个）

列说明：收集项为事件名 / 客户端事件 / 主要属性；用途为业务用途；保留期为上限，到期由
汇总任务物理删除或匿名化；是否关联身份指该事件是否写入 `contact_id`。

| 收集项 | 用途 | 保留期 | 是否关联身份 |
| --- | --- | --- | --- |
| `page_view`（页面浏览：页面路径、停留时长、来源页） | 小程序页面访问漏斗与改版评估 | 90 天 | No |
| `member_login`（登录：登录方式、登录结果、登录时间） | 登录审计与异常登录排查 | 180 天 | Yes |
| `resource_search`（资源搜索：关键词、结果条数、点击位次） | 搜索需求分析与资源供给优化 | 180 天 | No |
| `resource_detail_view`（资源详情浏览：资源类别、浏览时长） | 资源热度统计与推荐排序 | 180 天 | No |
| `resource_favourite`（资源收藏：资源 ID、收藏或取消） | 收藏列表同步与收藏转化分析 | 365 天 | Yes |
| `intent_submit`（提交意向：意向类别、意向状态） | 商机流转跟进与撮合效果评估 | 1095 天 | Yes |
| `contact_request`（请求对接：目标企业、对接状态） | 资源对接撮合与推荐命中率统计 | 730 天 | Yes |
| `message_send`（站内消息：会话类型、消息长度区间） | 消息送达与产品活跃度统计 | 365 天 | Yes |
| `event_registration`（活动报名：活动 ID、报名状态） | 活动报名管理与签到联动 | 730 天 | Yes |
| `checkin_scan`（场地签到：场地 ID、签到方式） | 场地运营与签到履约统计 | 365 天 | Yes |
| `profile_update`（资料修改：修改字段名、修改次数） | 资料质量度量与 CRM 回写核对 | 730 天 | Yes |
| `my_tab_open`（「我的」页打开：入口来源） | 会员中心入口转化与设置引导 | 90 天 | No |
| `account_logout`（退出登录：退出方式、退出时间） | 会话安全审计与登录维持策略 | 180 天 | Yes |

## 3. 不收集的数据

| 类别 | 说明 |
| --- | --- |
| 设备唯一标识 | 不采集 IMEI、IDFA、IDFV、OAID、Android ID、MAC 地址、序列号 |
| 敏感个人信息 | 手机号、证件号、邮箱、银行卡号即使出现在属性值中也在上报前被替换为占位符 |
| 第三方分析 SDK | 不接入任何第三方分析 / 归因 / APM SDK，事件只写入客户自有数据库 |
| 地理位置精确定位 | 签到只记录场地 ID 与签到方式，不记录经纬度 |

## 4. 注销与保留期治理

- 会员在「我的」中申请注销（`POST /api/v1/member/account/deletion`）后，后台任务：
  1. 软删除该联系人的 `track_identity_link` 全部记录；
  2. 把 `track_event_raw` 中该联系人的 `contact_id` 全部置空；
  3. 把 `track_agg_daily` 中该联系人的汇总记录匿名化（`contact_id` 置空、置 `deleted_at`）；
  4. 复核剩余引用数为 0 后写 `track_op_log`（状态 done），否则写 failed 供重试。
- 保留期到期：`track_event_raw` 按 `occurred_at`、`track_agg_daily` 按 `stat_date` 清理。
