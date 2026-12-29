---
name: shotcraft
description: 分镜工作台。用户说「拆这个视频」「按这条参考片做一条新的」「把第 N 镜换成 XX」「封面换人」「台词改掉」「出成片」时使用：调用 ShotCraft 把参考视频拆成镜头，在右侧浏览器里展示分镜墙供逐镜修改，支持对话直接改，最后用本机 ffmpeg 出片。
user-invocable: true
---

# ShotCraft 分镜工作台

一条参考视频 → 拆成镜头 → 右侧改 → 本地出片。

## 铁律

1. **不碰用户的原始素材**：只读源视频，所有产物写进工程目录。
2. **不把素材传到任何云端**：拆解、渲染全在本机。
3. **一份数据**：H5 改的和对话改的都是 `<工程>/project.json`，改完必须落盘。
4. **不擅自改时长和顺序**：镜头时间来自原片，除非用户明确要求。

## 环境

- 引擎目录：`D:\AI\SHUCHU DB\shotcraft`
- python：系统 python 3.10+（引擎零依赖）
- ffmpeg：`SHOTCRAFT_FFMPEG` 或 PATH；本机在 `D:\AI\rea-video\tools\ffmpeg-9.1-full_build\bin`
- 默认端口 8765

## 流程

### ① 建工程

```powershell
$env:PYTHONPATH='D:\AI\SHUCHU DB\shotcraft'
python -m shotcraft new "<视频路径>" --root "<工程目录>" [--work "<rea-video 拆解目录>"]
```

- 有 rea-video 拆解产物就带 `--work`，直接吃镜头表、台词、素材引用。
- 没有就只建一条单镜头工程，再逐镜手工拆（不推荐）。
- 命令会输出镜数、总时长、抽了几张首帧。

### ② 起服务

```powershell
python -m shotcraft serve --root "<工程目录>" --port 8765
```

必须**后台常驻**，别占住当前终端。启动后 `GET /api/health` 返回 `{"ok":true}` 才算成功。

### ③ 右侧展示

用右侧工作区开一个 browser tab 指向 `http://127.0.0.1:8765/`，让用户直接看到分镜墙。
不要生成 HTML 文件让用户下载——那是旧做法。

### ④ 用户改 / 对话改

H5 里改会自己保存。用户如果在对话里说，就调 API：

```powershell
# 改单镜（只传要改的字段）
curl.exe -X PATCH "http://127.0.0.1:8765/api/shots/11" -H "Content-Type: application/json" -d "{\"action\":\"still\",\"stills\":[\"D:/素材/医院.jpg\"]}"

# 改台词
curl.exe -X PATCH "http://127.0.0.1:8765/api/shots/13" -H "Content-Type: application/json" -d "{\"line\":\"我找的是王楠楠给我扎的针\"}"
```

字段：`action`(keep/still/clip/skip)、`stills`、`clip`、`line`、`hint`、`subtitle_y`、`subtitle_size`。

用户给的是图片文件时，先 `PUT /api/upload?name=xxx.jpg` 传文件拿路径，再写进 `stills`。

### ⑤ 看这一镜

`POST /api/preview/<镜号>` → 轮询 `GET /api/jobs/<job>` → 完成后 `<img src="/media/preview/<镜号>.mp4">`。
改完一处就给用户看一眼，别攒到最后。

### ⑥ 出成片

先自检，再出：

```powershell
python -m shotcraft check --root "<工程目录>"
python -m shotcraft render --root "<工程目录>" --out "<工程目录>/out/final.mp4"
```

或 `POST /api/render` 走服务（有进度条）。二十镜约十秒。自检有 error 时会被拦住，确实要出加 `--force`。

## 声音：四种方案

改字幕不动声音。用户说"把这句改成 XX"时，先问清楚是**只改字幕**还是**连读音一起改**。

| 方案 | 怎么做 |
|---|---|
| `source` 保留原声 | 默认，什么都不动。**传了配音也不会生效**（check 会提醒） |
| `mix` 只换改过的句子 | 上传 `assets/voice/shot_00N.wav`，**只有这几镜**的原声整段静音换成配音，其余一个采样不碰 |
| `tts` 全部用配音 | 每镜都要有配音，缺的镜静音 |
| `mute` 静音 | 不要声音 |

```powershell
curl.exe -X PUT "http://127.0.0.1:8765/api/audio" -H "Content-Type: application/json" -d "{\"mode\":\"mix\"}"
```

配音上传：`PUT /api/voice/{镜号}?name=x.wav`（裸字节），文件落到 `assets/voice/shot_00N.wav`。

**响度已自动处理**，不用你操心：先量原片说话多大声，把所有配音调到那个电平，成片再整体过到 -14 LUFS。原片音轨一个采样都不动。实测原始音量差 18dB 的两条配音，出片后差 0dB。**别自己再压音量，会打破平衡。**
出片后看 `render_report.json` 的 `shot_levels`（逐镜音量表），某镜明显偏小会被点出来；出片结果里的 `audio.note` 若提到"配音太轻、提满了还差"，就是那条配音得重录。

**必做**：每镜把「原片这一镜说的是」填进 `voice` 字段。填了之后 check 才能发现"字幕改了但声音没改"。

### ⑦ 交付

`present_files` 交付成片。附一句：改了几镜、总时长、有没有回退。

## 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 字幕叠成两层 | `keep` 镜头原片已有烧字 | 保持 `subtitle.mode = "auto"` |
| 音画越到后面越不同步 | 图片段没锁帧率 | 引擎已修；升级后重跑 render |
| 成片比计划短 | 有 `skip` 镜 | `skip` 会出黑场保时长，若真删需重排时间轴 |
| 找不到 ffmpeg | 不在 PATH | 设 `SHOTCRAFT_FFMPEG` |
| 中文变方块 | 字体缺 | 设 `SHOTCRAFT_FONT` 指向中文字体 |
| 自检报"字幕改了但声音没改" | `voice` 与 `line` 不一致且这镜没配音 | 要么改 `voice`，要么上传配音 |
| 自检报"传了配音但方案是保留原声" | 方案没切 | 切 `mix`，配音才会生效 |
| 自检报"配音响度只有 -40 LUFS" | 录音太小 | 让用户重录，别硬提（会放大底噪） |
| 成片整体响度报警 | 不在 -18~-11 LUFS | 极少数源片特别响/特别轻，加 `--force` 或换源 |
| 出片卡住不动、CPU 拉满 | 音轨滤镜无限流 | 旧版本 bug，升级后已修 |
| 横图塞进竖屏被人裁掉头 | 比例差太多 | 换图，或在 check 里忽略 |

## 和 rea-video 的关系

拆解那一步交给 rea-video（Apache-2.0，Copyright JuneYaooo），它是**外部依赖**，不是本项目代码。
不要把它的源码拷进本仓库改名发布；要二次分发就保留它的 LICENSE 和 NOTICE。
