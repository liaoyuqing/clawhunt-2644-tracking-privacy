# clawhunt-2644-tracking-privacy

埋点隐私合规交付（订单 2644，S3-TRK-013 会员空间平台 · 埋点隐私合规）：

- `trackingsdk/` 上报前敏感值过滤、事件目录、静态检查扫描器、依赖清单扫描、收集清单解析
- `server/` FastAPI 上传/注销接口、注销后台任务、SQLAlchemy 2 模型
- `docs/tracking-collection-inventory.md` 埋点数据收集清单（13 个事件）
- `scripts/` 三个 CI 门禁：设备唯一标识静态检查、第三方分析 SDK 检查、收集清单检查
- `docs/checks/`、`docs/evidence/` 真跑出来的检查日志与证据

## 运行

```
python -m pytest -q                       # 默认 SQLite，62 项
$env:TRACK_TEST_PG_URL='postgresql+psycopg://...'  # 同一套用例跑 PostgreSQL 16
python scripts/check_forbidden_device_id.py
python scripts/check_no_analytics_sdk.py
python scripts/check_collection_inventory.py
```

数据库地址与口令只从环境变量读取（`DATABASE_URL`、`TRACK_ORG_ID`），仓库内不含任何连接串。
