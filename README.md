# ShotCraft · 分镜工作台

把一条参考视频拆成镜头，在浏览器里逐镜改（换人 / 换场景 / 换图 / 改台词 / 不要这镜），
然后**用本机 ffmpeg 直接出成片**。不调云服务，不上传素材，全程离线。

![界面](docs/screenshot.png)

- **本地优先**：拆解、改、渲染都在自己电脑跑，素材不出门。
- **一份数据**：`project.json` 是唯一真相，H5 点按钮改的和对话里说一句话改的是同一份文件。
- **不用构建**：纯 Python 标准库 + 一个单文件 HTML，`git clone` 完就能跑。

---

## 1. 现在的流程（实测能跑通）

以一条 40 秒竖屏口播片为例，全流程 8 步：

```
① 上传 / 放入视频          yuanS.mp4（720×1280 30fps 40.47s）
        ↓
② 拆解                    rea-video decompose → 20 个镜头、镜头表、首帧、人声/BGM 分离
        ↓
③ 建工程                  shotcraft new → project.json（20 镜，自动抽 20 张首帧）
        ↓
④ 起服务                  shotcraft serve → http://127.0.0.1:8765
        ↓
⑤ 右侧浏览器里逐镜改       每个镜头：保留 / 换图 / 换视频 / 不出；改台词；写修改意图
        ↓  （自动保存，也可以直接在对话里说“第 11 镜换成医院那张”）
⑥ 看这一镜                 单镜渲染成 mp4，当场放出来看效果
        ↓
⑦ 出成片                  shotcraft render → 逐镜渲染 → 拼接 → 盖音轨
        ↓
⑧ 验收                    40.47 秒 / 720×1280 / 30fps，误差 1ms
```

实测数据：20 镜整片渲染 **≈10 秒**（i5 级别 CPU，`-preset veryfast`）。

### 命令速查

```bash
# 建工程（可带 --work 直接吃 rea-video 的拆解产物）
shotcraft new video.mp4 --root work/demo --work work/demo/breakdown

# 起工作台
shotcraft serve --root work/demo --port 8765

# 出成片
shotcraft render --root work/demo --out work/demo/out/final.mp4
```

---

## 2. 理想流程 vs 现在

| 环节 | 理想 | 现在的 ShotCraft | 还缺 |
|---|---|---|---|
| 上传视频 | 在豆包里丢一个视频就开始 | `shotcraft new <视频>` | 从对话附件自动接（需 skill 层） |
| 拆解 | 一个 skill 搞定 | 调 rea-video，产出直接吃进工程 | — |
| 右侧展示 | 拆完右侧自动出现分镜墙 | `sidebar` 打开 `127.0.0.1:8765` | 服务端口写死，需改成自动发现 |
| 逐镜修改 | 点图就能改，改完立刻看 | 已实现（换图/换视频/不出/改台词/字幕位置） | 拖拽调时长、框选区域 |
| 对话修改 | 说“第 11 镜换成医院” | API 已留 `PATCH /api/shots/{id}` | 对接自然语言（skill 层解析） |
| 生成替换素材 | 缺图时自动生成 | 只吃现成图 | 接图像生成 |
| 出片 | 点一下就出 | 已实现，10 秒 | 转场、变速、音效 |

---

## 3. 架构

```
┌─────────────────────── 一个本地进程 ───────────────────────┐
│                                                            │
│  web/index.html  ──REST──▶  shotcraft/server.py            │
│  （分镜墙 / 编辑面板）        │                              │
│                             ├─ project.py   project.json   │
│                             │   （唯一数据源，自动保存）      │
│                             ├─ render.py   ffmpeg 引擎      │
│                             │   逐镜 → 拼接 → 盖音轨        │
│                             └─ ffmpeg.py   探测 / 定位 / 字体│
│                                                            │
└────────────────────────────────────────────────────────────┘
         │ 可选：拆解交给 rea-video（Apache-2.0，外部依赖）
         ▼
   rea-video decompose → shotlist.json / 首帧 / 人声分离
```

### 数据模型

一个镜头在 `project.json` 里长这样：

```json
{
  "id": 11,
  "start": 21.5, "end": 24.0, "duration": 2.5,
  "action": "still",
  "stills": ["D:/素材/协和外科楼.jpg"],
  "line": "这一家特别火",
  "hint": "换成医院外景，白天",
  "subtitle_y": 0.503
}
```

`action` 四种：`keep` 用原片 / `still` 用图推拉 / `clip` 用替换视频 / `skip` 黑场留时长。

### 两个必须知道的坑（已修）

1. **字幕不能画两层**：`keep` 镜头原片本来就有烧字，再叠一层会重影。
   默认 `auto` 模式只给 `still` / `clip` 补字，`keep` 沿用原片。
2. **时长会漂**：图片输入不给 `-framerate 30` 时 ffmpeg 按 25fps 读，
   每镜少几帧，20 镜累积差 0.8 秒，音画就错位了。现在每镜按帧数锁死，全片误差 1ms。

---

## 4. 目录

```
shotcraft/
├─ shotcraft/          引擎（5 个文件，零第三方依赖）
│  ├─ ffmpeg.py        ffmpeg/ffprobe 定位、字体探测、执行封装
│  ├─ project.py       project.json 读写、导入拆解产物、抽首帧
│  ├─ render.py        逐镜渲染 + 拼接 + 音轨
│  ├─ server.py        本地 HTTP 服务与 REST API
│  └─ cli.py           命令行入口
├─ web/index.html      H5 工作台（单文件，无构建）
├─ skill/SKILL.md      给 AI Agent 用的技能说明
├─ docs/
└─ LICENSE / NOTICE
```

---

## 5. 环境要求

- Python ≥ 3.10（只用标准库）
- ffmpeg / ffprobe 在 PATH，或设 `SHOTCRAFT_FFMPEG` / `SHOTCRAFT_FFPROBE`
- 中文字体：Windows 自动用微软雅黑，macOS 用苹方，Linux 用文泉驿/Noto；
  也可用 `SHOTCRAFT_FONT` 指定

---

## 6. 依赖与致谢

拆解环节调用 [rea-video](https://github.com/JuneYaooo/rea-video)（Apache-2.0，
Copyright JuneYaooo）。它是**可选的外部依赖**，本项目不包含也不修改它的代码；
不装它也能手工填镜头表跑通全流程。详见 [NOTICE](NOTICE)。

本项目自身代码为原创，按 Apache-2.0 发布。

## 7. 路线图

- [ ] 对话直接改片（自然语言 → `PATCH /api/shots/{id}`）
- [ ] 缺图时自动生成替换素材
- [ ] 拖拽调整镜长 / 框选要保留的区域
- [ ] 转场（淡入淡出、白闪）与变速
- [ ] 字幕批量导入 SRT，替换音轨后自动对齐
- [ ] macOS / Linux 一键脚本
