# cobsquay（44）

**所属领域**：系统与存储  
**子方向**：畸形字节流对抗编解码 · 港口吊具遥测  
**帧机理**：COBS + SLIP 字节填充（`END=0xC0`，`ESC=0xDB`，非嵌套 TLV）

## 功能页

登录、吊次遥测投喂、填充帧沙箱、正式吊次册、拒帧廊、线速稳定板。

默认值班账号：`quay01` / `quay01`。

## 本地开发

```bash
cd projects/44-cobsquay
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
set COBSQUAY_DB=data/cobsquay.sqlite
set PYTHONPATH=backend
.venv\Scripts\uvicorn cobsquay.app:app --reload --port 14811
```

浏览器访问：<http://127.0.0.1:14811/>

## 容器一键起

```bash
docker compose up -d --build
```

服务映射端口 **14811**，SQLite 卷挂载至 `/app/data/cobsquay.sqlite`。

## 测试

```bash
set PYTHONPATH=backend
pytest -q
python scripts/count_loc.py
```

## cobsquay-01 专项（END 缺失禁出正式吊次）

任务卡 `cobsquay-01`（样本 `QY-END-MISS-01` · 甲一泊位 · HOIST-ALPHA）已落地：
统一帧裁决器 + 三读口同源状态 + 甲/乙双口径（本班选定甲路径）+ 争用幂等 + WAL 连接池性能加固。
完整验收记录、压测脚本与实测数据见 **[QY01.md](./QY01.md)**。

```bash
PYTHONPATH=backend .venv/bin/python -m pytest tests/test_qy_cobsquay01.py -q   # 14 项专项
bash scripts/run_qy01_server.sh                                                  # 起 14811
.venv/bin/python scripts/qy01_stress.py                                         # 压测+多目标验收
node scripts/qy01_render_smoke.cjs http://127.0.0.1:14811 /tmp/jsdom-smoke/node_modules/jsdom
```

页面：登录（quay01/quay01）、吊次遥测投喂、填充帧沙箱、正式吊次册、拒帧廊。


## 环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `COBSQUAY_DB` | `data/cobsquay.sqlite` | SQLite 路径 |
| `COBSQUAY_SESSION_SECRET` | 开发缺省值 | 登录令牌 HMAC 密钥 |

十五刀说明见 [CUTS.md](./CUTS.md)。