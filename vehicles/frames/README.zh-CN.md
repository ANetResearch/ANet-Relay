# 机架库

从 [Wren Frame Archive](https://www.wrenfpv.cn/)（一个 FPV 机架档案站）采集的 35 个机架：参数、零件、电机几何，
以及许可允许的模型。清单见 [CATALOG.md](CATALOG.md)，设计说明见 `docs/design/15-framelib.zh-CN.md`。

## 仓库里有什么

| 位置 | 内容 |
|---|---|
| `backend/relay/framelib/catalog.json` | 全部 35 个机架的数据，随后端打包 |
| `backend/relay/framelib/models/<id>/model.glb` | 许可允许再分发的模型（目前 2 个），附署名 |
| `vehicles/frames/CATALOG.md` | 给人看的清单表 |
| `backend/tools/framelib_collect.py` | 采集工具：`fetch` 下载到本地缓存，`build` 生成上面三样 |
| `vehicles/frames/.cache/` | 本地缓存（原始描述、零件清单、全部模型），不进 git |

每个机架的数据：

- **档案里的参数**：布局（正 X、宽 X 及角度、DC、X8、六轴、火箭）、轴距、桨寸、飞塔 / 图传 / 电机孔位、摄像头宽度、
  内部高度、材料与工艺、设计师、开源地址与提取码、许可。
- **零件表**：每个零件的名称、类别（机臂、层板、铝柱、镜头座……）、包围盒尺寸，能算出体积的带体积。
- **电机位置**：机体轴（前、左、上）下每个电机相对中心的毫米坐标。
- **实测值**（从模型和零件表算出）：机臂和层板厚度、碳板体积与约重（按 1.55 g/cm³）、电机最大间距、前后轮距、
  前臂夹角。多数机架的实测电机间距与档案标注的轴距相差不超过 0.3 mm，个别手填的轴距有出入（MV5 差 9.2 mm）。
- **模拟机机型**：轴距和桨寸取自档案；起飞重量和电池按同级别的典型装机估计（见设计说明 §4），不是该机架的实测值。

## 模型与许可

档案里的机架授权状态不同，本仓库是公开的，所以只有明确允许再分发的模型进了 git：

| 状态 | 数量 | 处理 |
|---|---|---|
| 已开源，许可允许再分发（CC0、CC BY） | 2 | 模型随仓库，署名见 `backend/relay/framelib/models/README.md`；许可按档案的记载，原始页面拦截自动访问，未在原站核实 |
| 已开源，许可禁止商用（CC BY-NC-SA） | 1 | 只收参数 |
| 已开源，未说明许可（多在 MakerWorld、网盘、GrabCAD） | 17 | 只收参数，附原始发布地址 |
| 未开源（2），或档案未说明（13） | 15 | 只收参数 |

参数（尺寸、孔位）是事实数据，全部收录并注明来源。需要其余模型时在自己的机器上取：

```bash
python backend/tools/framelib_collect.py fetch          # 下载到 vehicles/frames/.cache，逐个请求
python backend/tools/framelib_collect.py build          # 重新生成 catalog.json 和 CATALOG.md
```

把某个机架的 `model.glb` 放到 Relay 数据目录的 `framelib/<id>/model.glb`，`GET /library/frames/<id>/model` 就能取到它。
这些文件的使用以各自设计师的条款为准。

## 怎么用

- **界面**：选中一架模拟机，检视器里“机型”一栏的“从机架库选择”，选一个机架后应用。
- **接口**：`GET /library/frames`（可按桨寸、布局、孔位、关键字筛选）、`GET /library/frames/{id}`、
  `POST /sims {"frame": {"library": "mark4"}}`、`PUT /sims/{id}/frame {"library": "mark4"}`。
- **智能体**：MCP 与 Copilot 的 `relay_frames`；SDK 的 `library_frames()`、`library_frame(id)`、`set_frame(sim, library=...)`。
