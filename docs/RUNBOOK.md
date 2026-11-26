# 运维手册 (RUNBOOK)

> 面向「服务出问题了怎么办」。架构说明看 [`document.md`](../document.md)，当前状态看 [`PROGRESS.md`](./PROGRESS.md)。

---

## 1. 服务概览

> Docker 部署的对应操作（重启、日志、改配置）见 [`DOCKER.md`](./DOCKER.md) §3；本节针对裸机 systemd 部署。

**日常操作先看 Web 的「自动搬运」页**（2026-10-07 起）：服务在不在线、正在处理哪个视频的哪一步、下一轮几点、上一轮的判定分布、
最近的投稿和失败、mover 日志，都在那里；改频道 / 规则 / 处理参数 / 上传线路、暂停扫描、立即扫一轮、B 站扫码登录也在那里。
Web 和 mover 怎么协作见 [`document.md`](../document.md) §4.3。下面的命令是 Web 打不开、或者要查更早的日志时用的。

| 项 | 值 |
|---|---|
| systemd 单元 | `bili-mover.service`（`/etc/systemd/system/`，仓库内 `automation/bili-mover.service` 只是模板） |
| 进程 | `venv/bin/python3 mover.py`，工作目录 `automation/` |
| 循环周期 | `config.json` 的 `check_interval_seconds`（当前 1800s） |
| 每轮处理上限 | `max_uploads_per_cycle`（当前 3） |
| 日志 | `journalctl -u bili-mover` |

### 常用操作

```bash
systemctl status bili-mover                    # 只读，无需 sudo
journalctl -u bili-mover -n 100 --no-pager
journalctl -u bili-mover -f | grep -E "should process|投稿成功|投稿失败|CLI 失败"

# 需要密码，AI 不能直接跑，请用户在会话里执行：
! sudo systemctl restart bili-mover
```

### 什么时候需要重启

| 改动 | 需要重启？ |
|---|---|
| `automation/config.json` 的 `upload` 段 | ❌ **投稿时实时读盘**，改完立刻生效 |
| `automation/config.json` 其余部分 | ❌ 每轮循环开头读一次，**改动要下一轮才生效**（一轮最长 30 分钟）；想马上生效点 Web 上的「立即扫描」 |
| Web 上提交的投稿任务 | ❌ mover 休眠时每 3 秒看一次队列，处理视频时在两个视频之间插空 |
| Gemini key（Web「系统设置」或 `.env`） | ❌ 每个视频新起的 `entry_cli` 先读 `.env` 文件，下一个视频就用新 key |
| `backend/**`（含 `media_downloader.py`） | ❌ 每个视频新起 `entry_cli.py` 子进程 |
| `cookies.txt` | ❌ 每次下载重新复制 |
| `automation/mover.py` | ✅ 代码常驻内存 |
| `automation/history.json` 手工改动 | ✅ 且有顺序要求，见 §3 |

---

## 2. 凭据与外部依赖

| 凭据 | 位置 | 用途 | 失效表现 |
|---|---|---|---|
| YouTube cookies | `cookies.txt`（仓库根，git 忽略） | yt-dlp 下载鉴权 | `Sign in to confirm you're not a bot`；先于它出现的是 `The provided YouTube account cookies are no longer valid`（见 §5.2） |
| B 站会话 | `automation/cookies.json` | biliup 投稿 | 投稿失败，日志提示重新 login |
| Gemini API Keys | `.env` 的 `GOOGLE_API_KEYS` | 翻译 / LLM 分段 | 翻译阶段报错 |

Docker 部署下这三样都在 `userdata/`：`userdata/cookies.txt`、`userdata/cookies.json`、`userdata/.env`。
下面的裸机命令在 Docker 里的对应写法：

```bash
./docker-start.sh check                                   # 验 cookie / key / 代理，替代下面手工 grep 的大部分
docker compose run --rm setup bash -c "cd /app/userdata && ../venv/bin/biliup login"     # B 站扫码（终端版）
./docker-start.sh shell                                   # 进容器，之后 §6 的探测脚本按原样跑（venv 在 /app/venv）
```

B 站扫码那条以前写的是 `cd /app/automation`：biliup 把 `cookies.json` 写在工作目录，`/app/automation` 不是挂载出来的目录，
容器一退出登录信息就没了。必须在 `/app/userdata` 里跑（向导也是这么做的）。

### 更新 YouTube cookies

导出要求 —— **必须是完整导出**，半残的 cookie 比没有更糟（见 §5.2）：

1. 浏览器开**无痕窗口** → 登录 YouTube
2. 用 cookie 导出扩展导出 **全部** cookie（Netscape 格式）
3. **立刻关掉无痕窗口**，不要再访问 YouTube（否则浏览器会轮换 token，把导出的那份作废）
4. 覆盖到仓库根 `cookies.txt`（Docker：`userdata/cookies.txt`），去掉 Windows CRLF，权限设 600

```bash
cp cookies.txt cookies.txt.bak-$(date +%Y%m%d)
sed 's/\r$//' /mnt/c/Users/<user>/Downloads/cookies.txt > cookies.txt
chmod 600 cookies.txt
```

Mac mini 上不用扩展（10-26 实测）：用一个全新的 Chrome 配置目录代替无痕窗口，登录后退出这个实例，再用 yt-dlp 从配置目录读出
cookie。读的时候 macOS 可能弹钥匙串授权（Chrome Safe Storage）。配置目录用完就删，别再用它打开 YouTube：

```bash
P=<临时目录>/yt-login-profile
open -na "Google Chrome" --args --user-data-dir=$P --no-first-run --proxy-server=http://127.0.0.1:7897 \
  "https://accounts.google.com/ServiceLogin?service=youtube&continue=https://www.youtube.com/"
# 用户登录后退出这个实例（⌘Q 或 kill -TERM 它的主进程，cookie 才会落盘），然后在任意装了 yt-dlp 的 venv 里：
python3 -I -c 'import sys; from yt_dlp.cookies import extract_cookies_from_browser as e
j=e("chrome", profile=sys.argv[1]); j.filename=sys.argv[2]; j.save(ignore_discard=True, ignore_expires=True)' \
  "$P/Default" new-cookies.txt
```

这样导出的文件只有那个配置里的几十条 cookie（约 8 KB，旧的整浏览器导出约 20 KB），这是正常的，下面的校验照样要过。

**校验是否合格**——三条都要过：

```bash
# 1. .youtube.com 上必须有 LOGIN_INFO
grep -P '\tLOGIN_INFO\t' cookies.txt && echo "✅ 已登录态"

# 2. 必须是新会话：LOGIN_INFO 的值要和上一份不同。相同说明浏览器里仍是那个已被 Google
#    作废的会话，重导多少遍都没用；只有在无痕窗口重新登录才能拿到新会话
for f in cookies.txt cookies.txt.bak-*; do printf "%-40s %s\n" $f \
  "$(awk -F'\t' '$1==".youtube.com" && $6=="LOGIN_INFO"{print $7}' $f | head -1 | sha1sum | cut -c1-8)"; done

# 3. .youtube.com 上应有完整的一方认证组：SID HSID SSID APISID SAPISID __Secure-1PSID ...
#    只有 __Secure-3P* 的是残缺导出，能过 yt-dlp 的登录判断，但服务端不认
awk '!/^#/ && NF>=7 && $1 ~ /youtube\.com/ {print $6}' cookies.txt | sort -u
```

最终以 §6 的实测脚本为准，并且要看到 **0 次**「cookies are no longer valid」警告（见 §5.2）。

### 更新 B 站会话

**首选 Web：「自动搬运 › 概览 › B 站投稿账号 › 重新扫码登录」**，用 B 站手机 App 扫码确认。登录成功才替换 `cookies.json`，
旧文件备份成 `cookies.json.bak-<时间>`；返回的数据里没有 SESSDATA 就不覆盖。这张卡片还会显示登录的用户名和到期日
（SESSDATA 有效期约 180 天，剩不到 14 天变黄），并用 nav 接口确认会话没被 B 站作废。

终端版（Web 打不开时）：

```bash
cd automation && ../venv/bin/biliup login    # 交互式，生成 cookies.json（Docker 见上面，要在 /app/userdata 里跑）
```

扫码在 Web 进程里是另起一个子进程做的，不要改回直接调 stream_gears，原因见 §5.11。

---

## 3. `history.json` 语义（改它之前必读）

`automation/history.json` 是一个已处理视频 id 的 **JSON 数组**（当前约 6500 条）。普通跳过和成功投稿的视频不会再被处理；自动投稿连续失败达到上限的 `gave_up` 视频，会在 1 天自动恢复窗口内按冷却重试，窗口过期后不再处理。

写入的地方：命中排除词、关键字不匹配、**投稿成功**（自动扫描的和 Web 提交的投稿任务都是 mover 进程写，Web 进程只读），以及自动投稿达到失败上限后进入 `gave_up`。
普通处理失败不写入，所以下一轮会重试；`gave_up` 每次连续失败 3 次后冷却 1 小时再试，首次进入 `gave_up` 后最多自动重试 1 天。

mover 每轮开头会把磁盘上的 history 并进内存集合（吸收 `backfill.py` 这类外部进程写的 id，避免重投）。这只会让内存变多，
不改变下面「内存集合会覆盖磁盘」的结论。

### 致命陷阱：内存集合会覆盖磁盘

`mover.py` 的 `save_history()` 在写盘前会**先把磁盘内容并集进内存集合**（为了兼容 `backfill.py` 并发追加）。后果是：

> 只要 mover 进程还活着，它内存里的那份 history 就是权威。你在磁盘上删掉的 id，会在它下一次写盘时被原样并回来。

**曾经踩过**：2026-08-29 直接改磁盘后等着重启，结果运行中的进程在中途醒来写了一次盘，29 条删除全部复活，白做一轮。

### 正确的删除姿势

必须是 **停服务 → 改文件 → 起服务** 三步连成一个原子操作，中间不能有进程持有旧内存集合：

```bash
! sudo systemctl stop bili-mover && python3 scripts/prune_history.py <id...> && sudo systemctl start bili-mover
```

如果做不到停服务，退而求其次：确认进程正在休眠（日志最后一行是 `😴 等待 1800s`），算出下次醒来时间，在那之前完成删除 + 重启。删完务必核对 `已加载历史记录: N 条` 这行日志确认新进程读到的是清理后的数量。

---

## 4. 过滤规则语义

`automation/config.json` 每个频道：

- `keyword` —— **标题和描述都查**。标题没命中才去拉描述（每条约 10 秒，且是最容易触发 YouTube 风控的请求，所以放在最后）。
- `exclude` —— **只对标题生效**，命中即跳过并写入 history。

### 为什么 exclude 不能作用于描述

排除词一旦和 keyword 有**子串重叠**，就会形成死锁。真实案例：

```
keyword = "#newsevery"
exclude 含 "every"
```

判定顺序是「先查排除词、再查关键字」，而 `#newsevery` 本身就包含 `every`。于是**每一个真正该被处理的视频，都会先命中排除词被丢掉**，匹配率恒为 0。服务看起来一切正常（每轮扫 300 个视频、无报错），只是再也不产出——静默失效，最难发现的那种。

2026-08-27 到 08-29 停产两天就是这个原因。修复方式是把描述层的排除词检查整个删掉。

### `exclude` 里的 `every` 是有意保留的，不要删

现在 `exclude` 只作用于标题，所以 `every` 不再和 keyword 死锁，但它**仍在干活**：
日テレ的『every.特集』（美食 / 生活 / 街录类专题）描述里同样带 `#newsevery`，
靠描述无法和普通新闻区分，**标题里的 `every.特集` 是唯一的区分信号**。
用户明确只要普通新闻、不要这类专题，所以这条排除词是过滤器而非误配。

09-07 有人（AI）又把它当成 08-29 那个 bug 的残留查了一遍，实测拉了
`EwAI8HI54Ks` / `DfjuPKvutoc` 的描述确认确实含 `#newsevery`，才发现是有意为之。
**在动这个词之前先问用户要不要『every.特集』**，不要凭「语义冲突」自行判断。

### 起点水位：`backfill.mode`（新账号 / 新部署必看）

`playlist_items` 故意开得很大（example 300，生产也是 300），是为了服务停机几天后能把漏掉的视频追回来。
副作用是**新账号第一次启动会把频道最近这几百个存货全搬上去**；迁移时如果没带 `history.json` 也一样。`config.json` 的 `backfill` 段控制这件事：

| `mode` | 行为 | 用在 |
|---|---|---|
| `all`（缺省，缺 `backfill` 段时也是它） | history 之外的全补 | 一直在跑的老账号 |
| `since_first_start` | 以本部署**第一次启动**的时间为起点，往前多算 `lookback_hours`（默认 24）小时；更早发布的视频直接写入 history 跳过 | 新账号、全新部署 |

起点写在 `state.json`（裸机 `automation/`，Docker `userdata/`）的 `first_start_at`，**之后重启不会推后起点**，
所以「第一次启动 → 现在」之间漏掉的照样补。`lookback_hours` 改了下一轮就按新值算，不用重置。
要真正重置起点：停服务 → 删 `state.json` → 启动。

发布时间来自 `yt-dlp --flat-playlist` 加 `youtubetab:approximate_date`，是把列表页的「3 時間前」换算出来的
近似值（精度小时 / 天），不多打请求。拿不到时间的条目（极少）不受水位限制，走正常过滤。
日志里每轮开头有一行 `🧭 起点水位: 只处理 … 之后发布的视频`，被水位跳过的会打印 `⏭️ 跳过 (发布于 …，早于起点 …)`。

### 排除词是裸子串匹配

不做词边界检查，所以 `死` 会命中「起死回生」、`害` 会命中「利害」。
实测误伤率不高（09-07 复查：9 条 `死` 命中里 1 条是成语 `wByz7sJm-Rk`），现状接受。

### 定期清理：`cleanup.keep_days`

每个投稿的视频在本地留下约 370 MB：`data/downloads` 里的原视频（`.f399.mp4` / `.f251.webm` / 合并后的文件）和 `.wav`，
加上产出目录里的成品。按 10-07 前后每天 12–20 条算，一天 4–7 GB，不清理三四周就写满磁盘。

mover 每轮开头删一次「超过 `keep_days` 天没动过」的文件。缺省 7；写 0 关闭。config 每轮重读，改了下一轮生效。

| 目录 | 删什么 | 留什么 |
|---|---|---|
| `data/downloads` | 下载的视频、音频、`.asr.json` / `.translated.json` / `.corrections.json` / `.ass` 缓存、封面原图 | `*_bilingual.mp4` / `.jpg`：Web 界面做的成品，媒体库显示的就是这些 |
| 产出目录（裸机 `automation/data`，Docker `userdata/data`） | 搬运的成品和封面，已经投到 B 站 | 无 |

- 只看目录下一层的普通文件，不递归、不碰子目录。`userdata/` 根下的 key、cookie、history 不在范围内。
- 「没动过」取 mtime 和 ctime 里较新的那个。yt-dlp 抽音频时会把 `.wav` 的 mtime 设成源视频的 mtime，
  重跑时文件是新写的、mtime 却是旧的；只看 mtime 可能把 Web 界面正在处理的文件当成旧文件删掉。
- 一直失败的视频（§5.6），缓存过期被删后，下一次重试会重新下载、转写，只是慢一点，不会因此出错。
- 删了东西会打一行 `🧹 已清理 N 个超过 7 天的文件，释放 X GB`，没删就不打。

---

## 5. 故障处置

### 5.1 服务在跑但两天没有新投稿

不是崩溃，多半是过滤规则静默失效。按顺序排查：

```bash
# 1. 服务活着吗
systemctl status bili-mover
# 2. 有没有视频进入处理阶段
journalctl -u bili-mover --since "2 days ago" | grep -c "should process"
# 3. 如果是 0，看跳过原因的分布
journalctl -u bili-mover --since "2 days ago" | grep -oP '跳过 \(\K[^)]+' | sort | uniq -c | sort -rn
```

如果跳过原因集中在某一个排除词上，回去看 §4。

### 5.2 `Sign in to confirm you're not a bot`

**先确认是不是间歇性的**（同一个视频反复测，见 §6）。成功率 30~50% 说明是 cookie 问题，不是代码问题。

根因通常是 cookie 不完整。但要理解真正的机制 —— 不是「缺了几个 cookie 所以鉴权弱」，而是：

> cookie 残缺到让 yt-dlp **误判为未登录**，于是它放行了 `tv_simply` 客户端；而 `tv_simply` 根本不带 cookie 裸奔，全靠运气过风控，所以时好时坏。

按 §2 重新导出完整 cookie 即可。**但注意换完会引出 5.3 的问题。**

#### 第二种根因：会话被 Google 作废

`not a bot` 之前先出现这行 WARNING，就是这个：

```
The provided YouTube account cookies are no longer valid. They have likely been
rotated in the browser as a security measure.
```

yt-dlp 打它的条件是：某次响应之后 cookie jar 里的 `LOGIN_INFO` 没了，即 YouTube 在响应里
把会话清掉了。之后同一进程的请求都是匿名请求，成功与否全看风控运气，所以表现同样是
「时好时坏、成功率 30~50%」。**这时的成功不代表 cookie 在工作。**

两个容易踩的坑：

- **重导出来的可能还是同一个死会话。** 在平时用的浏览器里导出，拿到的永远是浏览器当前
  持有的那个会话；它已经被服务端作废，浏览器自己却不一定表现出来。换上去毫无改善时，
  先按 §2 第 2 条比对 `LOGIN_INFO`，再去怀疑别的。
- **不要拿带着死 cookie 的成功率去比较别的变量**（出口、客户端、版本）。那是运气的方差，
  不是变量的效果。先把警告降到 0，再做别的对比。

判定：

```bash
journalctl -u bili-mover --since "2 days ago" | grep -c "no longer valid"   # >0 就是这个
```

处置：无痕窗口重新登录后按 §2 导出、校验、实测；要看到 0 次警告才算好。

失败的视频不会进 history（`mover.py` 只在投稿成功后 `history.add`），会自动重试，不用补投；
代价是每轮 `max_uploads_per_cycle` 的配额被失败占掉。

### 5.3 `Requested format is not available` / 画质悄悄掉到 360p

这两个症状都来自 yt-dlp 的 `player_client` 选择（`backend/engines/media_downloader.py`）。三条互相牵制的约束：

| 客户端 | 支持 cookies | 能拿 GVS PO Token | 结果 |
|---|---|---|---|
| `tv_simply` | ❌ | ✅ | 一旦 cookie 是真登录态，yt-dlp 打印 `Skipping client "tv_simply" since it does not support cookies`，只剩 storyboard 图片格式 |
| `web` | ✅ | ❌ | DASH 全被丢弃，静默退回 360p 的 itag 18 |
| `mweb` | ✅ | ✅ | 10-07 到 11-18 用它，完整 DASH，1080p。**11-19 起 https 格式被 SABR 收走，只剩 itag 18**（第六条） |
| **`default` + `mweb`** | ✅ | ✅ | **当前使用（11-20 起）**。`default` 是 yt-dlp 自带的组合，2026.10.26 带 cookies 时为 `web_embedded, tv_samsung, web`，1080p 来自 `tv_samsung`（格式 URL 里 `c=TVHTML5`）；mweb 留作兜底 |

另外一条独立的坑：

> **千万不要加 `nocheckcertificate: True`。** `yt-dlp-getpot-wpc` 插件没有声明支持 `DISABLE_TLS_VERIFICATION`，一旦开启该选项，PO Token 框架会**静默跳过**这个 provider，于是拿不到 GVS PO Token，所有 DASH 格式被丢弃，或退回 `android_vr` 的无 token 直链（YouTube 只放行前 ~10MB 就 403）。全程零报错，唯一症状是画质掉到 360p。

PO Token 由 `yt-dlp-getpot-wpc` 插件提供，它会**真的拉起一个无头 Chrome**（日志里的 `Launching youtube.com in browser` / `successfully removed temp profile /tmp/uc_*`）。这是正常现象，不是异常。

**第三条独立的坑（2026-09-19 Docker 首跑踩到）**：PO Token 拿到了，仍然 `Only images are available`，
`-v` 里有 `n challenge solving failed ... Ensure you have a supported JavaScript runtime`。yt-dlp 2025.11 起解 n 参数
要两样东西：`yt-dlp-ejs` 脚本包（`pip install "yt-dlp[default]"` 才带）和一个 JS 运行时（默认只自动启用 **deno**；
node 得在每个调用点加 `--js-runtimes node`，Python API 也要配，所以不用 node）。`-v` 第一屏的
`[debug] JS runtimes:` 一行显示 `none` 就是这个问题。requirements 里已固定 `deno` 的 PyPI 二进制包，
Dockerfile 把 `venv/bin` 加进了 PATH。裸机上 `venv/bin/yt-dlp -v` 同样看这一行。

**第四条**：`yt-dlp-getpot-wpc` 1.0.0 配 nodriver 0.50 会 `AttributeError("'NoneType' object has no attribute 'send'")`，
而且插件失败后不缓存浏览器实例，**每个 PO Token 请求都新开一个 Chrome**，几十个 Chromium 能把宿主机 load 打到 40。
1.1.2 修了并锁定 `nodriver==0.50.3`。看到这个报错先查插件版本，不要先怀疑 Xvfb / DISPLAY。

**第五条（2026-10-08，Mac 重启后踩到）**：同一个容器**重启**（不是重建）到第二次，Xvfb 就起不来了，之后每条视频都是 360p。
10-07 23:28 那次 Mac 重启，OrbStack 两分钟内把容器起了两次（23:26 那次 Clash 还没起来，23:28 又一次）。之后 17 小时投出去的
6 条全是 640x360，服务本身一切正常。

- 日志：每次取 PO Token 都是 `[pot] Error fetching PO Token from "wpc" provider: PoTokenProviderError('failed to start browser:
  ... Failed to connect to browser ... One of the causes could be when you are running as root ...')`，然后是
  `mweb client https formats require a GVS PO Token which was not provided` 和 `Downloading 1 format(s): 18`。
  **报错里说的 root / `no_sandbox` 是误导**：进程本来就是 app 用户，补上 X 显示后同样的配置立刻恢复 1080p。真正的原因是没有显示，Chrome 起不来。
- 机制：重启不清容器的可写层，`/tmp/.X99-lock` 和 `/tmp/.X11-unix/X99` 都还在。Xvfb 只在锁里的 PID 已经不存在时才把它当旧锁删掉；
  容器每次启动 PID 都从 1 数起、启动顺序固定，新 Xvfb 正好拿到锁里那个 PID（也就是它自己），于是报
  `Server is already active for display 99` 退出。第一次重启通常没事（首次启动多跑了 useradd / chown 等命令，PID 不一样），
  从第二次起必现，而且一直坏到容器重建。旧 entrypoint 等的是 socket 文件，旧 socket 也还在，所以连等待都直接「成功」，没有任何输出。
- 现在 entrypoint 起 Xvfb 之前先删掉旧锁和旧 socket（此时容器里还没有 Xvfb，残留的一定是旧的）。Xvfb 真起不来时，
  `docker compose logs` 里会有一行 `⚠️  Xvfb 没起来`。
- 判定：`docker compose exec mover ps -eo pid,stat,comm | grep Xvfb` 没有输出或状态是 `Z`；`docker compose exec mover cat /tmp/xvfb.log`
  里是 `already active`；`grep -c "Downloading 1 format(s): 18" userdata/runtime/mover.log` 大于 0。
- 不重建容器的救急办法（web 和 mover 各做一次，不影响正在处理的视频；下一次下载就恢复）：

  ```bash
  docker compose exec -T -u app mover bash -c 'rm -f /tmp/.X99-lock /tmp/.X11-unix/X99; setsid nohup Xvfb :99 -screen 0 1280x800x24 -nolisten tcp -ac >/tmp/xvfb.log 2>&1 </dev/null &'
  ```

**验证重启不能只看服务在线**：要么等一次真实下载、看日志里的 format，要么跑 §6 的探针（期望 `399(1080) + 251(audio)`）。

**第六条（2026-11-19，YouTube 改了 mweb）**：11-19 16:10 起自动投稿全是 640x360，到 11-20 凌晨发现时已经投了 12 条。
Xvfb、PO Token、cookies 都正常，只是 YouTube 把 mweb 客户端的 https 格式改成了 SABR-only 流（yt-dlp issue #12482）。

- 日志：PO Token 照常 `Minting gvs PO Token for mweb`、不报错，紧接着
  `Some mweb client https formats have been skipped as they are missing a URL. YouTube may have enabled the SABR-only streaming experiment`，
  然后 `Downloading 1 format(s): 18`。和第五条的区别：这里没有 `PO Token which was not provided`。
- 当时的 yt-dlp 2026.08.19 换哪个客户端都不行（mweb / default 都是 18，`web_safari` 只剩图片，`tv` 报 `The page needs to be reloaded`）。
  升到 2026.10.26 后 mweb 仍然是 18，`default` 拿到 `399(1080) + 251`，来自 `tv_samsung`。所以两样都要：升级 yt-dlp，
  且不再只写 mweb。
- 现在是 `player_client: ['default', 'mweb']`：跟着 yt-dlp 的默认组合走，YouTube 再改时 `./docker-start.sh update` 升级 yt-dlp 往往就够了；
  mweb 万一恢复也还能用。代价是每条多取一次 mweb 的 PO Token，约 10 秒。
- 判定：`grep -c "Downloading 1 format(s): 18" userdata/runtime/mover.log` 大于 0，或者对最近成品
  `ffprobe -show_entries stream=width,height`。先看 `SABR` 还是 `PO Token which was not provided`，前者升级 yt-dlp / 换客户端，后者查 Xvfb / 插件。
- 处置顺序：在一次性容器里（`docker run --rm -m 1g`，`userdata` 只读挂载）把新版 yt-dlp `pip install --target /tmp/pylib` 装进去、
  `PYTHONPATH=/tmp/pylib` 跑 §6 探针比较客户端，有结论再 `./docker-start.sh update`。不要 `docker exec` 进生产容器装包。

**第七条（2026-11-25，YouTube n challenge 换了 player JS）**：11-25 至 11-26 自动投稿连续失败，错误从 `Requested format is not available` 看起来像客户端 / SABR，
但真正的根因在前面的 `[jsc:deno]`：`TypeError: a.addOnDisposeCallback is not a function`。YouTube 新 player 的 `main` JS variant 不再能被当前 n challenge solver 解析，
挑战失败后 `web_embedded`、`mweb` 的格式都缺失，只剩图片；WPC PO Token 和 Xvfb 是正常的。

- 线上当时是 yt-dlp 2026.10.26 + yt-dlp-ejs 0.8.0 + Deno 2.9.7；失败时 player 为 `b485e332`。这是 yt-dlp issue #18123，和“PO Token provider 拿不到 token”不同。
- yt-dlp 2026.11.23 修复：使用 `tv` JS variant。`media_downloader.py` 和 setup 向导自检都显式设
  `extractor_args.youtube.player_js_variant = ['tv']`；Dockerfile 的独立 yt-dlp 升级层强制 `>=2026.11.23`，避免容器重建时退回有问题的版本。
- 已验证：从生产失败队列挑出的 3 个视频，在 yt-dlp 2026.11.23 + `default,mweb` 下都返回 `399+251 / 1080p`。
- 以后日志若出现 `addOnDisposeCallback`、`n challenge solving failed` 或随后的 `Only images are available`，先看容器 `yt-dlp --version` 是否低于 2026.11.23，并确认 `player_js_variant` 仍是 `tv`。

### 5.4 B 站投稿失败 `client error (Connect)`

**根因：B 站部分上传节点的 TLS 证书过期了。** 不是网络抖动，也不是代理问题。

`client error (Connect)` 是表层错误，真正的原因埋在 biliup 报错的最内层：

```
├─▶ error sending request for url (https://upos-cs-upcdnbldsa.bilivideo.com/...)
├─▶ client error (Connect)
╰─▶ invalid peer certificate: certificate expired: verification time 1788010016 (UNIX),
    but certificate is not valid after 1783746060 (4263956 seconds ago)
```

**看报错一定要翻到最后一行**，前面几层都不说明问题。

2026-08-29 实测，`bldsa` 这条线解析出 14 个 IP，**其中 7 个的证书 2026-07-11 就过期了**：

| 线路 | 节点数 | 证书有效 | 证书过期 |
|---|---|---|---|
| `tx` | 6 | 6 | 0 |
| `bda2` | 1 | 1 | 0 |
| `bldsa` | 14 | 7 | **7** |

于是每次上传是在 14 个节点里轮询，**50% 概率撞上坏证书**。biliup 内部那 5 次 reqwest 重试解决不了——它在同一条线上退避，握手照样失败。换个新进程会重新解析，所以进程级重试大约一半能救回来；实测有一次连挂两次、第 3 次才过。

#### 处置：钉一条证书干净的线

`automation/config.json` 已经钉到 `tx`。**`upload` 段是在投稿那一刻实时读盘的**，改完立刻
生效、不用重启也不用等下一轮——这正是为了救火：其余配置项在循环开头读一次，改了要等下
一轮，而一轮最长 30 分钟，够失败好几个视频。

```json
"upload": { "line": "tx", "retries": 3, "retry_delay_seconds": 60 }
```

进程级重试保留作为兜底，但正常情况不该再被触发。

#### 怎么复查线路的证书健康度

B 站什么时候续证书不由我们决定，`tx` 也可能哪天轮到它过期。投稿又开始失败时，先跑这个：

```bash
now=$(date +%s)
for line in tx bda2 bldsa; do
  H="upos-cs-upcdn$line.bilivideo.com"; good=0; bad=0
  for ip in $(getent ahostsv4 $H | awk '{print $1}' | sort -u); do
    end=$(timeout 8 openssl s_client -connect "$ip:443" -servername "$H" </dev/null 2>/dev/null \
          | openssl x509 -noout -enddate 2>/dev/null | cut -d= -f2)
    [ -z "$end" ] && continue
    [ "$(date -d "$end" +%s)" -lt "$now" ] && bad=$((bad+1)) || good=$((good+1))
  done
  printf '%-6s 有效 %d 过期 %d\n' "$line" "$good" "$bad"
done
```

挑一条 `过期 0` 且节点数多的换上去即可。可选线路：`bldsa` `cnbldsa` `andsa` `atdsa` `bda2`
`cnbd` `anbd` `atbd` `tx` `cntx` `antx` `attx` `bda` `txa` `alia`。

**注意**：`curl https://upos-cs-upcdnXXX.bilivideo.com/OK` 这种探测**不可靠**——它每次只碰到
一个 IP，好坏全看运气，测出来的成功率是随机的。必须逐 IP 查证书。

#### 一个错误的中间结论

最初把这个归因为「上传 CDN 连通性波动 + biliup 选中了探测超时的线路」。选线日志里那个
`cost: 340282366920938463463374607431768211455`（`u128::MAX`，探测超时的哨兵值）确实可疑，
但它是伴随现象不是原因——真正的原因一直在报错最后一行写着，只是当时没往下翻。

**注意**：投稿失败不会写入 history，视频下一轮会自动重排，所以不会丢。

### 5.5 Gemini 返回 400 `User location is not supported for the API use`

不是 key、配额或代码问题，是**出口 IP 被拒**。Gemini 按出口 IP 段拒绝，而且：

- **哪段干净是会变的。** 同一个出口两周内从全过变成全拒、又从全拒变回可用，都实际发生过。
  不要把任何一条当成永久答案，也不要在文档里记「X 段可用」这种结论——记方法。
- **Google 不同服务的黑名单不一样。** 对 Gemini 干净的出口对 YouTube 不一定干净，反之亦然。
  一边出问题时别顺手改另一边的路由。
- 间歇性失败（时好时坏）说明请求走了不止一条出口，或者出口在多个 IP 之间轮换。

#### 代码侧：重试在两条路径间轮换

`backend/utils/gemini_transport.py` 不押注单条路径：

| attempt | route | 说明 |
|---|---|---|
| 0, 2, 4 | `direct-v4` | 代理换成 `socks5://` 且本地解析 DNS + 钉死 IPv4。服务端只收到 IP 字面量，匹配不上按域名的分流规则，落到直连出站 |
| 1, 3, 5 | `default` | 保持原有代理环境变量，走服务端正常的域名分流 |

任何一条还活着流水线就能跑。失败日志带路径名，便于判断哪条挂了：

```
⚠️ Attempt 1 failed (route=direct-v4): ...
```

某条路径一旦返回这个 400，**本进程后续就不再用它**（日志一行 `🚫 Gemini rejected route ...`），
上表的轮换只在两条都活着时成立。不剔除的话，一条死路径会吃掉一半重试次数和退避时间。
每个视频是新的 `entry_cli` 进程，所以路径恢复后下一个视频自然会用上，代价是每个视频一次快速 400。
因此**日志里每个视频一条 direct-v4 的 400 不代表故障**，判断路径死活要跑下面的探测脚本
（它显式指定路径，不受剔除影响）。

**决定性的是本地解析，不是 IP 版本**——`socks5` 本地解析不加 v4 限制效果相同，而 `socks5h`
（服务端解析）加了客户端的 v4 限制也没用，因为解析根本不在客户端发生。钉死 IPv4 只是为了
不依赖本地解析器恰好把 A 记录排在前面。

想关掉绕行：设 `GEMINI_PROXY=""`，全部尝试走 `default`。想调优先级：改 `ROUTES` 顺序。

#### 判断哪条出口挂了

```bash
# 两条路径各打 N 次，打印 ok/N 和第一条错误
venv/bin/python3 scripts/probe_gemini_routes.py 8
```

两条都是 0/N，说明服务端的出口整体出了问题（比如分流出站掉线、或者所有出口都被封），
代码侧无解，要去代理服务端处理。

#### 看清「Google 那条路」的真实出口

分流按域名走时，用 `cloudflare.com/cdn-cgi/trace` 之类看到的是别的规则的出口，不是 Google
那条。`dns.google` 本身命中 Google 域名规则，而它会把客户端网段以 EDNS Client Subnet 回显：

```bash
# 服务端分流（default 路径）的真实出口网段；多采几次能看出是不是在多个段间轮换
for i in 1 2 3 4 5 6 7 8; do curl -s -x http://127.0.0.1:10808 \
  "https://dns.google/resolve?name=o-o.myaddr.l.google.com&type=TXT" \
  | grep -oE 'edns0-client-subnet [^"]+'; done
# 本地解析 + --ipv4 看到的就是 direct-v4 路径的出口
curl -s --ipv4 -x socks5://127.0.0.1:10808 "https://dns.google/resolve?name=o-o.myaddr.l.google.com&type=TXT" \
  | grep -oE 'edns0-client-subnet [^"]+'
```

把采样结果和探测脚本的成功率对上，就知道该在服务端把 Google 出站钉到哪个网段 / 哪个
IP 族。钉好后重新采样确认只剩干净的那个段，再跑一次探测脚本。

#### 一个踩过的坑：别拿响应时间推断网络路径

排查时我们看到「成功的请求平均 2067ms、被拒的平均 901ms」，据此推断是两条不同路径。
**这个推理是错的**：400 是 Google 直接拒绝、根本不做模型推理，所以天然就快；200 要真的
生成内容，慢是推理耗时。LLM 接口的延迟差主要来自推理而非网络跳数，不能当路径指纹用。

要定位路径，用出口身份而不是延迟，方法见上面「看清 Google 那条路的真实出口」。

### 5.6 同一个视频每轮都失败

失败不写 history（§3），下一轮会重试。自动搬运**连续失败 3 次**（`automation_store.MAX_AUTO_ATTEMPTS`，
计数在 `runtime/failures.json`）后会写入 history，并记一条 `gave_up` 跳过（界面显示「多次失败已放弃」，带最后的报错）。
`gave_up` 冷却 1 小时后会自动重新处理；之后若仍失败，再连续尝试 3 次并进入下一轮冷却。**自动恢复窗口从首次进入 `gave_up` 起最多 1 天，重复失败不会延长截止时间；过期后该视频继续留在 history 并永久跳过。**这样能在故障恢复后补回视频，也避免错误视频无限重试、长期占用工作流。
Web 投稿任务和 backfill 只跑一次，不受这个限制。先数一下是不是只有一个视频：

```bash
journalctl -u bili-mover --since "3 days ago" | grep -oE "开始处理: .*\(([A-Za-z0-9_-]{11})\)" \
  | grep -oE "\([A-Za-z0-9_-]{11}\)" | sort | uniq -c | sort -rn | head
```

同一个 ID 出现十几次以上，就是确定性失败，换网络、等风控过去都不会好，要看具体报错修代码。
已知的两类见 §5.7、§5.8。

### 5.7 `[Errno 36] File name too long`

Linux 单个文件名上限是 **255 字节**，不是字符。日文 / 中文 UTF-8 每字 3 字节，约 80 个字的
标题再拼上 `.f399.mp4.part` 就超了。标题会变成好几种文件名（yt-dlp 中间文件、`.asr.json` /
`.translated.json` 缓存、mover 的 `--output`、中文重命名），每处都要截断，只修一处会在后面的
阶段再炸一次，而且是在下载、转写、翻译都跑完之后。

现在所有标题来源的文件名都截到 200 字节（`backend/utils/filenames.py`，mover 里有一份同样的），
余量留给后缀和 yt-dlp 截断**之后**才做的净化（`/` → `⧸` 每个多 2 字节）。
截断只影响文件名：标题翻译用的是 yt-dlp 元数据里的完整标题（`original_title`）。

副作用：改截断长度会改变缓存文件名，超长标题的旧缓存会失效、重算一次。

### 5.8 `Translation count mismatch ... missing indices [94, 95, ...]`

看起来像输出被截断，**其实不是**——JSON 是完整的。模型在批次中间把两个相邻碎片合成了一条，
之后每条译文都往前错一位，到末尾就「缺」了几个编号。缺的总在尾部就是这个症状。

温度 0 下这是**确定性**的：同一批重发多少次结果都一样，所以重试救不了。现在的处理是数量
不对就把批次对半拆开分别翻（≤10 条不再拆，回到普通重试）。50 条的半批实测能对齐。

**这个检查只能抓到数量不对的情况。** 模型在一处合并、另一处拆开时数量刚好对上，中间几行
译文会错位一行，校验看不出来。现象是字幕「慢一拍」，翻译本身没问题。见 PROGRESS 已知问题。

排查方法：把那一批原文和模型返回的 `index → translation` 对照打出来，找第一处译文对应的是
下一行原文的位置。

---

### 5.9 卡在 `Loading Whisper model`，CPU 几乎为零

症状：任务日志停在 `📡 Loading Whisper model: large-v3-turbo (cpu/int8)...`，之后只有一行 HF Hub 的匿名请求警告，
`entry_cli.py` CPU 个位数，十几分钟不动。Docker 首跑（09-19）就是这样，卡了 17 分钟。

机制有两层：

1. `WhisperModel(...)` 默认 `local_files_only=False`，huggingface_hub 每次都要先连 huggingface.co 核对版本，
   **哪怕模型早就缓存好了**。网络一抖就卡在这里，而不是卡在真正的下载。
2. 模型缓存可能是「看起来有、其实没完」：`snapshots/<rev>/` 里只有几个 json，`blobs/` 下是 `*.incomplete`
   （上一次下载被打断）。这时 hf_xet 走代理去收尾，会无限期挂住——那次文件已经是完整的 1,617,884,929 字节
   （等于服务端 `x-linked-size`），换普通 HTTPS 直连 1 秒就收尾完成。

现在的处置（都已进代码）：

- `transcription_engine.py` 先 `local_files_only=True`，本地完整就完全不碰网，失败才走下载。
- 镜像 `HF_HUB_DISABLE_XET=1`：普通 HTTPS 有读超时和 Range 续传，卡了会自己重试。
- `./docker-start.sh` 启动前跑 `setup --download-model`：没缓存就下（先代理后直连），有就两秒过。
  手动：`./docker-start.sh model`；试下载路径：`./docker-start.sh model --model tiny`。
- 向导 / `--check` 判断「已缓存」要求快照里真有 `model.bin`，不再被 `.incomplete` 骗过。

排查命令：

```bash
# 缓存到底完不完整（Docker 在容器里跑；裸机把 /models 换成 ~/.cache/huggingface）
ls -la /models/hub/models--*/snapshots/*/            # 应有 model.bin 软链
ls /models/hub/models--*/blobs/ | grep incomplete    # 有输出 = 没下完
# 卡住的子进程在等谁
cat /proc/<pid>/net/tcp | awk '$4=="01"'             # ESTABLISHED 却零流量 = 上游挂了
```

### 5.10 `[Errno 18] Invalid cross-device link`（只在 Docker 的 mover 上出现）

症状：mover 日志里视频已经压制完（`🎬 Executing FFmpeg command` 之后 `userdata/data/` 里有完整的 mp4），
紧接着 `Traceback ... os.rename ... Invalid cross-device link` → `❌ CLI 失败 (Code 1)`。失败不写 history（§3），
所以每轮都会把同一个视频重新压一遍再失败（§5.6 的确定性失败），还占掉一个处理名额。

机制：Docker 布局下下载缓存 `/app/data` 和 mover 的产出目录 `/app/userdata/data` 是两个 bind mount，
`Path.rename()` 就是 rename(2)，不能跨文件系统。裸机上两者在同一块盘；Web 界面的产出和下载缓存在同一个目录，
所以这两条路径都撞不上。2026-10-07 生产迁到 Docker 后 mover 第一次真正处理视频就踩到了（`fb4eba5` 改成 `shutil.move`）。

以后在 `backend/` / `automation/` 里移动文件，只要源和目标可能分属 `data/` 与 `userdata/`，就用 `shutil.move`，
同一目录内的 `os.replace`（history / state 的原子写）不受影响。

### 5.11 Web 页面整个卡死（扫码登录时）

症状：点「扫码登录」后二维码一直转圈，接着整个 Web 界面所有接口都没响应。10-07 实测时是重启容器恢复的；
按下面的机制，等二维码过期、轮询返回之后也会自己恢复（没实测）。

机制：biliup 自带的 `stream_gears.login_by_qrcode` 轮询扫码结果期间**一直攥着 Python 的 GIL**。放在 Web 进程的任何线程里调，
同进程的其他线程（包括 uvicorn 的事件循环）全部停住，直到二维码过期（约 3 分钟）。10-07 实测：后台线程等扫码时，
主线程 30 秒里一次都没跑到。单独跑 `get_qrcode` 很快、看不出问题，这个坑只在「等扫码」时出现。

现在的做法：`services/bilibili_account.py` 另起一个子进程（`services/bilibili_qr_login.py`）做扫码，按行把二维码和结果传回来；
关弹窗或重新生成二维码会杀掉旧进程。以后在 Web 进程里用 stream_gears 的任何函数，都要先确认它会不会长时间持有 GIL。

### 5.12 AI 原文纠错（`--fix-source-text`）改了什么、为什么没改

开着「AI 原文纠错」时，断句之后、翻译之前多一步（`engines/source_corrector.py`，界面上的「纠错」阶段）：
整片字幕连同 YouTube 标题、简介一次交给 Gemini（超过 400 行才拆），模型只回 `{行号, 错词, 正确词, 读音}`，
代码逐条核对通过才改原文。模型默认 `gemini-3.5-flash`，和翻译模型分开选：「系统设置 › 纠错引擎」管「仅生成」，
「自动搬运 › 处理与投稿 › 纠错模型」（`processing.correction_model`）管自动搬运和「生成并投稿」。之后的翻译请求只翻译。

**为什么从翻译里拆出来（10-11）**：以前是翻译时顺带改（`corrected_source` 字段），每批 100 行各管各的。
模型一边写中文一边重写日文原文：简体字混进日文（国際 → 国际、千葉 → 千叶），按自己的知识换人名（标题写着
硤合，字幕成了左右手 / 曾根 / 曽我 / 真鍋；岡本代表成了斉藤代表），还把别的行的内容并进来。

回放 54 条缓存视频（2763 行，逐行人工判定，`scripts/replay_asr_correction.py`）：

| | 改动行数 | 改对 | 改错 | 无害改写 | 判断不了 |
|---|---|---|---|---|---|
| 旧：翻译时顺带 | 214 | 129 | 47 | 21 | 17 |
| 新：单独一步（3.5-flash） | 228 | 218 | 0 | 7 | 3 |

两边都改对的 101 行；只有旧版改对的 28 行，多数是模型这次没提（那珂川、品薄），少数被下面的规则拦了
（新宿行為 → 新宿御苑 连变四个音、禁断 → 危害、玉城 → 玉木 和 諭吉 不在标题 / 简介里）。同一份回放用
`gemini-3.1-flash-lite` 做纠错：改错 6 行，主要是把标题里的人名套到读音相近的观众名字上。耗时中位数 3.5-flash
13.5 秒 / 视频（最长 35 秒），lite 1.8 秒。

**核对规则**（拒绝原因写在日志和 `.corrections.json` 里）：

| 原因 | 拦什么 | 回放里的例子 |
|---|---|---|
| `insertion_or_deletion` | 一边包含另一边：加字删字，不是听错 | 5%から → 5%旧マルハニチロが5%から |
| `reference_has_original` | 标题 / 简介写的就是原文 | 岡本 → 斉藤（标题「公明･岡本代表」） |
| `number_changed` | 数字变了，汉字数字也算 | 台風25号 → 台風15号 |
| `name_not_in_reference` | 引入标题 / 简介里没有的人名（两字以上） | 玉城 → 玉木、曽藍 → 曾根 |
| `same_word` | 同一个词换写法（假名 / 汉字 / 全半角） | 肛門癌 → 肛門がん、うぐい → ウグイ |
| `unreadable` | 正确词里有 MeCab 读不出的字，又不在标题 / 简介里 | 国際 → 国际 |
| `sound_mismatch` | 读音不够像 | 合憲 → 違憲（0.5）、千葉豪雨 → 能登豪雨（0.6） |
| `too_many_sounds_changed` | 连着变了三个音以上 | 内毛 → 市原市、ウミオス → 水産 |
| `not_in_line` / `ambiguous_in_line` | 错词不在那一行，或太短、在行里出现不止一次 | |

读音相似度 = 1 − 编辑距离 / 较长读音的长度，用 MeCab 的发音（コーセー）比。一般要 ≥ 0.55；引入标题 / 简介里没有的
地名、机构名要 ≥ 0.75；正确词的写法在标题 / 简介里出现过要 ≥ 0.34（人名 ≥ 0.65），MeCab 读不出的（硤合）
用模型给的读音比。MeCab 第一候选以外的读法（月代竹 读成 ツキヨタケ）要 ≥ 0.85。三个字以上的错词在别的行原样出现，
也一起改（日志里标 carried）。

**看它改了什么**：
- 日志（`mover.log`、Web 任务日志）：`🩹 ASR correction: N fixes applied (M carried ...), K rejected`，下面每条
  `✓ [行号] 错 → 对` 或 `✗ [行号] 错 → 对 (原因)`。
- `data/downloads/<标题>.corrections.json`：每条的读音、相似度、原因（跟着 §4 一起清理）。
- `.translated.json` 里改过的行多一个 `asr_text`，是改之前的识别结果。

**不挡投稿**：Gemini 连不上时打一行 `⚠️ ASR correction failed, translating the recognized text as is`，照常翻译。
非日语视频直接跳过。`.translated.json` 存在时纠错和翻译都跳过，想重跑先删它。

**调规则或换模型之前先回放**（换模型用 `--model`）：

```bash
docker compose run --rm -T setup bash -c '/app/venv/bin/python3 /app/scripts/replay_asr_correction.py --out /app/data/replay.json'
# 只改了核对规则：拿上一次存下的模型提议重判，不调 Gemini
docker compose run --rm -T setup bash -c '/app/venv/bin/python3 /app/scripts/replay_asr_correction.py --from /app/data/replay.json --out /app/data/replay2.json'
```

脚本打印每行的 ASR / 缓存里的结果 / 回放结果，对错要人看。标题取自文件名、默认不带简介（生产带），
结果会比上表稍差；`--descriptions` 可以补上。缓存只留 7 天，样本就是最近一周的视频。

读音对得上、意思不对的拦不住（金を → 菌を、禁断 → 近隣，lite 回放里出现过）。模型对近期的事知道得少
（字幕原话是「旧マルハニチロ ウミオス」，也就是改名后的公司名，lite 想把它改成「水産」），所以标题和简介比模型的知识优先。

### 5.13 字幕样式：视觉实验室的预览和成片对不上

**现在的做法（10-11 起）**：预览图不在浏览器里画，由服务器用压制成片的同一套代码出图（`services/subtitle_preview.py`）：
同一个 ASS 生成器、同一个 ffmpeg `subtitles` 滤镜、同一个镜像里的同一批字体，画在 1920x1080 的 yuv420p 画面上，再照浏览器
放成片的方式转回 RGB。改了字幕渲染相关的任何东西（生成器、滤镜、ffmpeg / libass 版本、字体包、预览的解码），都要跑
§6 的 `scripts/check_subtitle_preview.py`。

字体分两组：日文原文（振假名跟着它）和中文译文，可选的在 `backend/utils/subtitle_fonts.py`，全是 Debian 包里的开源字体：
日文 源ノ角ゴシック / 源ノ明朝 / BIZ UDゴシック / モトヤLマルベリ / クレー One，中文 思源黑体 / 思源宋体 / 霞鹜文楷。
挑的时候拿 54 条缓存视频的字幕查过缺字：得意黑缺「埼」「栃」（日本新闻天天出现），クレー One、BIZ UDゴシック、モトヤLマルベリ
各缺五百多个常用简体字，所以前者没收、后三个只给日文用；收进来的日文字体假名和汉字都是 1em 等宽，振假名的排法（按 1em 算位置）才对得上。

以前（libass-wasm 在浏览器里画）对不上的原因，以后换方案时别再踩：
- 预览自己拼 ASS：字体写的是 `Arial`（libass 回退成别的字体），振假名是手写的一行，和生成器排出来的不一样。
- 只给浏览器加载了思源黑体的常规体，没有粗体文件：日文默认字重 700，预览是算法加粗的假粗体，成片是真粗体。
- wasm 里的 libass、HarfBuzz（5.3.1）和镜像里的（libass 0.17.1、HarfBuzz 6.0.0）不是一个版本。

这几处是**静默**的，出问题时不报错，只是颜色或大小不对：

| 现象 | 原因 | 处理 |
|---|---|---|
| 换字体后同一个字号大了 45%（BIZ UDゴシック、モトヤLマルベリ） | libass 的字号按 (usWinAscent + usWinDescent) 换算，不是字面大小；这两个字体比例 1.0，思源黑体 1.448 | 生成 ASS 时字号乘 `win_ratio / 1.448`（`subtitle_fonts.size_scale`），同一个字号在哪个字体上字面都一样大；思源黑体系数 1，旧样式不变 |
| 成片里的颜色和设定的差 5~15 级（`#FFFF00` 显示成 255,240,0） | ffmpeg 5.1 的 `subtitles` 滤镜不管视频标的矩阵，一律按 BT.601 把字幕颜色换成 YUV；YouTube 源和成片都标 BT.709，播放器按 709 解。ASS 头里写 `YCbCr Matrix: TV.709` 5.1 也不认（10-11 实测） | 生成 ASS 时按源视频的矩阵反算颜色（`subtitle_generator.ass_color`）。中间色补偿后差 ≤1；纯黄、纯红超出范围只能补一点（纯黄 240 → 241），所以以前的中文黄字基本不变 |
| 预览比成片暗 2~6 级 | swscale 把 yuv420p 转 RGB 时只写 `in_range=tv` 不会把 limited range 扩开（灰 128 解成 126） | 预览的解码写全 `in_range=tv:out_range=pc:flags=accurate_rnd+full_chroma_int`（`subtitle_preview.display_filter`） |
| 预览的中间调比成片亮（灰 126 显示成 137） | 帧上带着 BT.709 的传递特性标记，ffmpeg 的 PNG 编码器据此写 `gAMA 1/1.961`，浏览器按它调亮度；浏览器放视频时不做这一步 | 编码前 `setparams` 标成 sRGB，PNG 带 `sRGB` 块 |
| 选了一个字体，成片却是别的字体 | 字体没装时 libass 不报错，悄悄换成 fontconfig 找到的别的字体 | `entry_cli` 开工前用 fc-list 查，没装就 `❌ Subtitle font is not installed`、退出码 2，不下载；预览接口返回 422；`./docker-start.sh check` 列出没装的字体 |

颜色那两条是 10-11 在 Chromium 里用色块逐个比出来的：修好之后，预览 PNG 和浏览器放成片显示的颜色一个不差，都等于设定值
（纯黄除外）。只在 Chromium 里比过；别的播放器（Safari、手机 App）怎么处理 BT.709 的伽马可能不一样，那是播放器之间的差别，
预览管不了。

**加一个字体**：Dockerfile 字体那一层加 Debian 包；`subtitle_fonts.FONTS` 加一行，`family` 用 `fc-list : family` 里的英文名，
`win_ratio` 是 OS/2 表的 (usWinAscent + usWinDescent) / unitsPerEm。镜像里跑单测（`test_subtitle_fonts` 会对着字体文件核对
`win_ratio`、确认装了），再跑 §6 的核对脚本。先拿缓存字幕查缺字，日文字体还要确认假名、汉字是全角等宽的（P 系列是比例宽度，
比如 BIZ UDPゴシック，振假名会对歪）。

### 5.14 Whisper 不要加 `hotwords` / `initial_prompt`（用户明确禁止）

起因：识别结果经常整条没有标点，turbo 和 large-v3 都这样，生产 `.asr.json` 里一千多字零句号的很常见；人名也常认错。
试过的做法：把视频标题加一句带标点的日语，作为 `hotwords` 传给 faster-whisper。`condition_on_previous_text=False` 时，
只有 `hotwords` 会作用到每个 30 秒窗口，`initial_prompt` 只影响第一个窗口。

10-11 实测（8 分钟新闻，容器 CPU、int8、beam 5，和生产参数一致）：
- turbo：标点回来了（句号 6 → 41），但丢了约 20% 的内容，4:00–4:30 等几段整段没有输出。
- large-v3：崩了，整条只剩 416 字，后半段是「きききき」「5050505050」这类重复。
- 标题里的人名（硤合）两个模型都没认对。

**用户的要求：这类提示词千万不能用。** 丢内容和乱码都是静默的，不报错。标点不全由分段兜住（MeCab + 停顿，
`segment_optimizer.py`），人名交给 §5.12 的纠错，它会参考标题和简介。新闻搬运要的是准确，不是速度，模型用 large-v3（10-11 起）；10-26 起用户为省内存改回 large-v3-turbo（§5.15）。

### 5.15 `CLI 失败 (Code -9)`，以及 mover 容器 /tmp 涨到几十 GB

**-9 是 SIGKILL，生产上只有内核 OOM 会这么做**，子进程来不及打印任何错误，日志最后一行通常是某句转写。确认：

```bash
docker exec bilingual-sub-generator-mover-1 grep oom_kill /sys/fs/cgroup/memory.events     # 次数
docker run --rm --privileged --pid=host alpine dmesg | grep -iE "killed process|invoked oom"  # VM 内核日志
```

10-13 17:10 到 10-19：`oom_kill` 451 次，固定几条新闻每次都在 large-v3 转写时被杀，其他照常成功。**和时长没有直接关系**：
死得最多的两条只有 8:28 和 7:38，每次都死在音频的同一秒（nFEGCC8g1p8 189 次都在 231.99 s，fwD3ix2tWJY 178 次都在 146.49 s，
`runtime/events.jsonl` 的 failed 事件里能数出来），是音频里某一段让解码的内存冲高。12 GB 下这两条只跑转写，峰值约 6.05 GB，没有用到 swap。
是 **OrbStack VM 的全局 OOM**（`global_oom`，不是容器限额，compose 没设内存上限）：VM 一共 8 GB（OrbStack `memory_mib: 8192`），
和 immich、openlist 等容器共用。

large-v3 的内存（cpu/int8、beam 5、词级时间戳、VAD，同一条 654 秒的新闻，每 10 秒采一次）：
- 加载完约 3.4 GB 常驻（模型文件是 fp16 的 2.9 GB，CTranslate2 读进来再转 int8）。
- 转写中平台期约 4.4 GB；末尾约 30 秒冒一个约 +2 GB 的尖峰，RSS 加 swap 合计 6.7–8 GB。尖峰两次都在，猜测是音频尾部的温度回退
  解码，和内容有关，所以总是同一批视频死。`ps` 看到的 RSS 很平，因为多出来的都被挤进了 zram，要看 `/proc/<pid>/status` 的 `VmSwap`。
- `MALLOC_ARENA_MAX=2`（10-19 起写在 compose 里）把平台期压到约 3.8 GB、峰值压到约 6.2 GB，耗时 312 → 322 秒。只靠它不够。
- 真正的限制是 VM 大小。turbo 小得多。当时用户要求搬运用 large-v3（§5.14）；**10-26 用户决定改回 `large-v3-turbo`**，
  要给别的服务留内存（只改了 config.json 的 `processing.whisper_model`，换回 large-v3 前先确认 VM 余量）。
- **10-19 00:40 按用户决定把 OrbStack VM 调到 12 GB**（`orbctl config set memory_mib 12288` 后 `orbctl stop; orbctl start`，
  所有容器跟着重启，之后要用新镜像重建 web / mover）。调完同一条视频在生产里整条流水线跑通：entry_cli 的 `VmHWM` 7.3 GB、
  `oom_kill` 0，成片 1920x1080，投稿 BV1DcnV6rEpV。注意整条流水线的峰值比单测转写（6.2 GB）还高，8 GB 的 VM 一定不够。
- **01:50 又按用户决定降到 10 GB**（显示 9.77 GiB）。12 GB 时 Mac（16 GB）只剩约 4 GB，补投两条长视频期间 macOS 报过一次内存压力警告，
  Claude 桌面端白屏；OrbStack 用过的内存也不会立刻还给 macOS（mover 空闲后 OrbStack Helper 仍占 2.2 GB + 压缩 1.2 GB）。
  10 GB 下实测：nFEGCC8g1p8 只跑转写峰值 6.05 GB、没用 swap、`oom_kill` 0；§6 探针 3/3 1080p。整条流水线峰值 7.3 GB，
  加 immich 等约 1 GB，余量约 1.5 GB。再出现 -9 先看这里，别直接调回 12 GB，用户的桌面也要用内存。

**OOM 的连带后果：/tmp 泄漏。** PO Token 插件（yt-dlp-getpot-wpc → nodriver）在 TMPDIR 里建 Chromium profile：
- 每次 yt-dlp 运行都会漏一个空的 `uc_*`：插件的 `is_available()` 和每次取 token 都 new 一个 nodriver `Config`，
  `Config` 构造时就 mkdtemp，只有真正拉起浏览器的那个会被登记清理。
- 拉起浏览器的那个 profile（用过约 55 MB）靠 nodriver 的 atexit 删除，进程被 OOM 杀掉就不会执行。451 次 OOM = 451 个满的 profile。
  6 天里 mover 容器可写层涨到 25.9 GB（`docker system df -v` 的容器 SIZE 一栏），一天约 4.5 GB。

10-19 起 mover 和 Web 任务给每个 yt-dlp / entry_cli 子进程一个独立 TMPDIR，进程不管怎么结束都整个删掉（`utils/child_tmp.py`）；
mover 每轮开头还会清掉 /tmp 下超过 6 小时的 `uc_*` / `org.chromium.Chromium.*` 目录。容器可写层应该一直在 MB 级，
再看到 GB 级就是又有地方绕过了 `child_tmp_env`。

---

## 6. 验证脚本

视觉实验室的预览和成片是不是一样（§5.13）。改了字幕生成器、压制滤镜、字体、ffmpeg / libass 版本之后跑：

```bash
docker compose run --rm -T setup bash -c 'cd /app && venv/bin/python3 scripts/check_subtitle_preview.py --video'
```

几组字体 / 颜色 × 深色、浅色、最近下载的视频画面三种背景。每组比三样：无损压一遍的成片和预览要一个像素都不差（渲染相同）；
按 BT.709 公式从成片的 YUV 算出来的颜色和预览在平坦区域差 ≤2（解码相同）；生产参数的有损成片只差 x264 的压缩误差。
10-11 的结果：12 组渲染全部 0 差，解码最大差 0.5，有损成片 PSNR 44~53 dB。最后一行 `✅ 预览和成片一致`，不过时退出码 1。

Gemini 两条出口的当前成功率：

```bash
venv/bin/python3 scripts/probe_gemini_routes.py 8     # 每条路径 8 次，打印 ok/n 和第一条错误
```

**改完 yt-dlp 相关配置后必须实测**，因为同样的配置在不同时间成功率可能完全不同。单次成功不能说明问题，要连测 5 次以上看成功率。

```bash
cd backend && cat > /tmp/probe.py <<'PY'
import sys, os, shutil, tempfile, urllib.parse, yt_dlp
sys.path.insert(0, os.path.dirname(os.path.abspath('.')) + '/backend')
from config.settings import HTTP_PROXY, YT_DLP_COOKIES
vid = sys.argv[1]
clients = (sys.argv[2] if len(sys.argv) > 2 else 'default,mweb').split(',')   # 默认 = 生产同款
fd, tmp = tempfile.mkstemp(suffix=".txt"); os.close(fd)
shutil.copyfile(YT_DLP_COOKIES, tmp)          # 永远用副本，别让 yt-dlp 写回主文件
cfg = {'format':'bestvideo+bestaudio/best','proxy':HTTP_PROXY,'socket_timeout':30,
       'extractor_args':{'youtube':{'player_client':clients,'player_js_variant':['tv']}},
       'skip_download':True,'quiet':True,'no_warnings':True,'cookiefile':tmp}
client = lambda f: urllib.parse.parse_qs(urllib.parse.urlparse(f.get('url') or '').query).get('c', ['?'])[0]
try:
    with yt_dlp.YoutubeDL(cfg) as y:
        info = y.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False)
    rf = info.get('requested_formats') or [info]
    print("OK  " + " + ".join(f"{f.get('format_id')}({f.get('height') or 'audio'})" for f in rf) + f"  c={client(rf[0])}")
except Exception as e:
    print("BOT" if "not a bot" in str(e) else f"ERR {str(e)[:80]}")
finally: os.unlink(tmp)
PY
for i in 1 2 3 4 5; do ../venv/bin/python3 /tmp/probe.py <video_id>; done
```

期望输出：`OK  399(1080) + 251(audio)  c=TVHTML5`，5/5 全过。第二个参数可以换客户端比较，比如 `mweb`、`default`。

**注意**：任何直接调 yt-dlp 的脚本都必须先把 `cookies.txt` 复制到临时文件再用。yt-dlp 会把响应的 `Set-Cookie` 写回 cookiefile，YouTube 风控时返回的是匿名 Set-Cookie，会一点点冲掉主文件里的认证 token。`mover.py:make_cookies_copy()` 和 `media_downloader.py` 都已经这么做了。

---

## 7. 补投单个视频

mover 在跑时最省事的是 Web「制作任务」选「生成并投稿 B 站」，粘贴链接即可：任务进 mover 的队列，和自动搬运用同一套处理参数
和投稿设置，结果（BV 号）在遥测页和「自动搬运 › 投稿队列」里看。任务的语义见 §9。

mover 没在跑、或者想在终端里盯着看时，用 `backfill.py`：

```bash
cd automation
../venv/bin/python3 backfill.py "<youtube_url>"                # 复用 config.json 第 0 个频道的分区/标签
../venv/bin/python3 backfill.py "<url>" --tid 21 --tags a,b    # 手动覆盖
../venv/bin/python3 backfill.py "<url>" --no-history           # 不写 history
```

它直接 import `mover.py` 的 `load_config` / `process_and_upload`，所以处理参数和自动搬运完全一致，不会出现两套逻辑漂移。写 history 时用的是同一个带文件锁的 `save_history`，与常驻服务并发安全。

### 换源：已经投出去的稿件换成新成品

投出去的视频本身有问题（比如 §5.3 那种静默掉到 360p），用 `scripts/replace_bili_video.py` 把稿件的分P换成重新生成的成品。
BV 号、标题、简介、标签、封面、分区、播放、点赞、投币、收藏、评论都保留。分P 的 cid 会变，挂在旧 cid 上的弹幕会丢，换之前看一眼弹幕数。
**不要删稿重投**：删稿不能恢复，这些数据全丢。biliup 没有换源命令；脚本照它 `append` 的做法改稿件，只是把分P换掉而不是追加。

1. 用当时的参数重新生成成品。在 `runtime/mover.log` 里找这条视频的 `执行命令:` 那一行，原样再跑一次，只把 `--output`
   换成一个临时目录（别覆盖 `userdata/data` 里的原成品）。转写、翻译有缓存，几分钟就好；YouTube 上标题改过的话缓存对不上，会重新转写、翻译。
2. 查现在分P的 filename：`docker compose exec -T -w /app/userdata mover /app/venv/bin/biliup show <BV>`，输出里的 `videos[0].filename`。
3. 先 `--dry-run`，没问题再去掉它正式跑：

   ```bash
   docker compose exec -T -u app -e HOME=/tmp mover /app/venv/bin/python3 /app/scripts/replace_bili_video.py \
       <BV> /app/data/<临时目录>/<成品>.mp4 --expect-filename <filename> --dry-run
   ```

提交后稿件依次是「审核中」「转码中」，最后回到「开放浏览」，这期间公开页面照常播旧版本。
脚本会等 B 站读出新文件的时长（转码一开始就有），再和本地比：biliup 的 Python 上传器某个分块连续失败时会悄悄跳过，
文件缺块时长就对不上，那就重新换一次。转码和审核要不要等、等多久，看 `biliup show` 或公开页面。
`--expect-filename` 不对、或者稿件不止一个分P，脚本什么都不动；对已经换好的稿件重跑一遍也会因此被拒绝。

批量换源（11-20 换了 8 条）的几个注意点：
- 先用 `biliup show` 看 `state_desc`。「已退回」的稿件（比如时政内容）不要换：换源就是一次编辑，等于把它重新送审。
- 原视频在 YouTube 上已经私享 / 删除的，没法重新生成，只能留着。
- 重新生成放在一次性容器里跑（`docker run --rm -m 4g`，挂载和 compose 一样），别 `docker exec` 进 mover。参数从 `执行命令:` 那行用正则取，
  `--output` 两边是带空格的日文文件名，别按空格切。
- 旧的 360p 原片（`.mp4`）还在 `data/downloads` 里不碍事：1080p 合并出来是 `.webm`，yt-dlp 会重新下载，缓存只复用转写和翻译。
- 换完把 `userdata/data` 里的旧成品也替换掉，媒体库里看到的才是 1080p。

---

## 8. 诊断「产出为零 / 最近没更新」

这个症状出现过三次，**三次都不是服务挂了**（两次过滤规则、一次确实没有匹配的视频）。
所以顺序是先量化判定分布，再怀疑故障——反过来会浪费大量时间在健康的组件上。

**快速版**：Web「自动搬运 › 概览」直接给出第一、二步的答案——服务在不在线、上一轮列出 / 新视频 / 命中 / 投稿的数量、
24 小时的跳过原因分布（关键词不匹配、命中排除词、早于起点、拉简介失败）。「最近动态」切到「全部」能看到每条跳过的视频和命中的
排除词。数据来自 `runtime/events.jsonl`，只覆盖 10-07 这个功能上线之后；更早的还是按下面翻日志。

### 第一步：服务活着吗

```bash
systemctl status bili-mover --no-pager | head -5
```

看 `Active: active (running)` 和 `since`。如果 `since` 很近说明刚重启过（可能崩过），
否则进程本身没问题，直接进第二步。

### 第二步：数判定分布

```bash
journalctl -u bili-mover --since "2 days ago" --no-pager > /tmp/mv.log

grep -c "should process"    /tmp/mv.log   # 命中并进入流水线
grep -c "关键字不匹配"       /tmp/mv.log   # 拉到描述但没有 keyword
grep -c "命中排除词"         /tmp/mv.log   # 被 exclude 干掉
grep -c "拉取描述失败"       /tmp/mv.log   # ⚠️ 见下面「静默陷阱」
grep -oE "命中排除词 '[^']*'" /tmp/mv.log | sort | uniq -c | sort -rn
```

怎么读：

| 现象 | 含义 |
|---|---|
| 三类计数**全为 0**，但有「发现 300 个视频」 | 窗口内全部已在 history —— 频道没发新视频，或 `playlist_items` 窗口太小被旧视频占满 |
| `关键字不匹配` 占绝大多数 | 正常。日テレ每天大量普通新闻不带 `#newsevery` |
| 某个排除词命中数异常高 | 看 §4，确认是过滤器还是误配。**别急着删，先问用户** |
| `拉取描述失败` > 0 | 真故障，见下 |

### 第三步：静默陷阱 —— 描述拉取失败会被当成「不匹配」

`mover.py` 里 `fetch_video_description()` 失败时，调用方按「关键字不匹配」处理，**把视频永久写入 history**。
也就是说 YouTube 风控导致的拉描述失败，表现和「这个视频确实不匹配」完全一样，
只在日志里多一行 `⚠️ 拉取描述失败`。（10-07 起它在动态里单独记成「拉简介失败」，日志是 `⏭️ 跳过 (拉取描述失败，按不匹配处理)`；
写 history 的行为没变。）

所以 `拉取描述失败` 的计数必须单独看。如果它非零，那些视频是被误丢的，
要按 §3 的姿势从 history 里捞回来，并检查 cookies（§2）。

### 第四步：确认某条被跳过的视频到底该不该跳

不要靠读标题推理，直接拉描述实测：

```bash
./venv/bin/yt-dlp --cookies cookies.txt --skip-download --ignore-no-formats-error \
  --print "%(description)s" "https://www.youtube.com/watch?v=<id>" \
  | grep -oiE "#newsevery"
```

有输出 = 描述确实命中 keyword，那它是被排除词拦下的；无输出 = 本来就不该处理。

---

## 9. Web 投稿任务（`jobs/`）

「生成并投稿」提交的任务存在 STATE_DIR 的 `jobs/<id>.json`（id 形如 `pub-20261007-155041-8e7110`），日志在同名 `.log`。
**只有 mover 执行它们**，Web 只负责创建、取消、重试。状态：

| 状态 | 含义 | 能做什么 |
|---|---|---|
| queued | 排队，等 mover 空出来 | 取消 |
| running | mover 正在处理（`stage` 是下载 / 转写 / 翻译 / 压制 / 投稿） | 等；不能取消（流水线跑到一半不好收拾） |
| done | 投稿成功，`result.bvid` 是 BV 号（拿不到时为空，去创作中心看） | — |
| failed | `error` 是原因（biliup 报错只留最后几行，完整的在任务日志里），`failed_stage` 是哪一步 | 重试（新建一个任务） |
| cancelled | 排队时被取消 | 重新提交 |

几个要知道的行为：

- **排队顺序**：每轮开头、两个视频之间、休眠期间（每 3 秒）都会先跑排队的任务，所以最多等 mover 处理完手上那一个视频。
  Web 任务不占 `max_uploads_per_cycle` 的名额。
- **mover 重启时正在跑的任务会被标成失败，不会自动重跑**：中断可能发生在 B 站已经收下稿件、还没来得及记账的时候，重跑就是重复投稿。
  日志里是 `⚠️ 上次退出时有 N 个 Web 投稿任务没跑完`。处理：去 B 站创作中心看有没有这条稿件，没有再点重试。
  所以**部署（重建容器）前先看「自动搬运」页没有进行中的任务**，和「等 mover 休眠」是同一个要求。
- **去重**：同一个视频已经在队列里，再提交会直接返回那个任务；扫描到 Web 任务正在处理的视频会跳过（不写 history）。
  投过稿（`uploads.jsonl` 有记录）或在 history 里又没有跳过记录的视频，提交时要确认一次。history 里有「跳过」动态的视频
  说明是被过滤掉的，直接放行。
- **处理参数**来自 `config.json` 的 `processing`（含 `style`），每个任务开始时现读；分区 / 标签默认用第一个频道的，提交时可以覆盖。
- 只保留最近 200 个任务（含日志），排队中和进行中的不删。

任务一直 queued 不动：先看概览页 mover 是否在线（离线时页面有提示：`ENABLE_AUTOMATION=1` + `./docker-start.sh`，裸机启动
`bili-mover`）；在线还不动，看日志页 mover 是不是卡在某个视频上（比如 §5.9 的模型加载）。

