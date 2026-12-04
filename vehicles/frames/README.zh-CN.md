# 机架库

从 [Wren Frame Archive](https://www.wrenfpv.cn/)（一个 FPV 机架档案站）采集的 35 个机架：参数、零件、电机几何，
以及全部模型和档案原件。清单见 [CATALOG.md](CATALOG.md)，设计说明见 `docs/design/15-framelib.zh-CN.md`。

## 仓库里有什么

| 位置 | 内容 |
|---|---|
| `backend/relay/framelib/catalog.json` | 全部 35 个机架的数据，随后端打包 |
| `backend/relay/framelib/models/<id>/model.glb` | 随应用打包的模型（目前 2 个，许可为 CC0、CC BY），附署名 |
| `vehicles/frames/archive/<id>/` | 档案原件，全部 35 个机架：`model.glb`（毫米，每个零件一个节点）、`info.json`、`parts.json`、拆解数据、缩略图、实拍照片 |
| `vehicles/frames/CATALOG.md` | 给人看的清单表 |
| `backend/tools/framelib_collect.py` | 采集工具：`fetch` 下载到 `archive/`，`build` 生成 `catalog.json`、`CATALOG.md` 和打包的模型 |

每个机架的数据：

- **档案里的参数**：布局（正 X、宽 X 及角度、DC、X8、六轴、火箭）、轴距、桨寸、飞塔 / 图传 / 电机孔位、摄像头宽度、
  内部高度、材料与工艺、设计师、开源地址与提取码、许可。
- **零件表**：每个零件的名称、类别（机臂、层板、铝柱、镜头座……）、包围盒尺寸，能算出体积的带体积。
- **电机位置**：机体轴（前、左、上）下每个电机相对中心的毫米坐标。
- **实测值**（从模型和零件表算出）：机臂和层板厚度、碳板体积与约重（按 1.55 g/cm³）、电机最大间距、前后轮距、
  前臂夹角。多数机架的实测电机间距与档案标注的轴距相差不超过 0.3 mm，个别手填的轴距有出入（MV5 差 9.2 mm）。
- **模拟机机型**：轴距和桨寸取自档案；起飞重量和电池按同级别的典型装机估计（见设计说明 §4），不是该机架的实测值。

## 模型与许可

档案里各机架的授权状态不同（`CATALOG.md` 的“开源”“许可”两列，按档案的记载）：

| 状态 | 数量 |
|---|---|
| 已开源，CC0 或 CC BY（Pragma 5、Forty 9） | 2 |
| 已开源，禁止商用（Basher 5，CC BY-NC-SA） | 1 |
| 已开源，未说明许可（多在 MakerWorld、网盘、GrabCAD） | 17 |
| 未开源（2），或档案未说明（13） | 15 |

全部模型和档案原件都在 `vehicles/frames/archive/`：项目负责人确认已取得授权（2026-12-01）。它们保留各自设计师的
条款，ANet Relay 的许可不适用于这些文件；对外使用某个机架的模型前，请看它的原始发布页。

安装包有两种分发版（`docs/design/15-framelib.zh-CN.md` §7）：

- **轻量版**自带 8 个模型（Pragma 5、Forty 9、Mark4、Mark5、奇美拉、虫骑士 2、CINE 50、战锤）。其余的在“机型”编辑器里选中机架后点“下载”，
  每个 1 到 8 MB，下载后按目录里的 SHA-256 校验，存到 Relay 数据目录的 `framelib/<id>/model.glb`，可以再删除。
- **全量版**（文件名带 `-full-`）自带全部 35 个模型，不需要联网。

从源码运行的 Relay 直接从 `archive/` 提供模型。模型缺省从本仓库对应版本标签下载；环境变量 `RELAY_FRAMELIB_URL`
可以指向别的镜像（目录结构为 `<id>/model.glb`）。

重新采集：

```bash
python backend/tools/framelib_collect.py fetch          # 只下载 archive/ 里没有的文件，逐个请求
python backend/tools/framelib_collect.py build          # 重新生成 catalog.json、CATALOG.md
```

## 怎么用

- **界面**：选中一架模拟机，检视器里“机型”一栏的“从机架库选择”，选一个机架后应用。
- **接口**：`GET /library/frames`（可按桨寸、布局、孔位、关键字筛选）、`GET /library/frames/{id}`、
  `POST /sims {"frame": {"library": "mark4"}}`、`PUT /sims/{id}/frame {"library": "mark4"}`。
- **智能体**：MCP 与 Copilot 的 `relay_frames`；SDK 的 `library_frames()`、`library_frame(id)`、`set_frame(sim, library=...)`。
