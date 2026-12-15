# AGENTS.md

## 功能验证要求（真实环境，禁止只跑类型检查就宣布完成）

任何功能性改动，报告完成前必须在用户实际接触的层面验证，并如实说明验证到哪一层、哪些没验证到。

### 验证层级（按改动所在层选择，逐层递进）

1. **模块级**：单元测试统一放 `tests/`（pytest），运行 `.venv/bin/python -m pytest tests/ -v`；监控调度/守卫/节奏门等纯逻辑一律先补单测（fake 网络层，见 `tests/helpers.py`），再用 `.venv/bin/python` 内联脚本打真实平台接口
2. **API 级**：`.venv/bin/python main.py --port 6006` 起服务，curl 走真实 HTTP；错误路径也要测（空参、不存在的 id、not_found）
3. **UI 级（前端改动必做）**：Playwright headless Chromium 走真实交互（点击、Dialog、删除联动）。`npm run build`/tsc 只是编译检查，**不算功能验证**

### 已知可用的真实测试数据

- 抖音有效房间：`https://live.douyin.com/M41736236688`（房间存在，长期未开播，主播"小葱头🍑"）
- 抖音失效判定：房间号改一位（如 `M41736236687`）或随机字符串 → 接口返回 `status_code` 10011/4001038，提示语是误导性的"当前服务繁忙"
- `config/recordings.json` 里有 10 条假 URL 测试任务（`live.douyin.com/test1`~`test10`），可作 invalid 用例；注意 `test9` 恰好是真实房间（主播"67."，剑网3）

### 测试数据保护

- 动 `config/recordings.json` 前先备份（cp 到 /tmp），测完恢复
- 通过 API 创建的测试任务，验证完必须删除，不留残留
- 验证脚本和截图放 /tmp，不进仓库

### Playwright 用法

- 环境：项目 venv 里 `pip install playwright`；chromium 已缓存在 `~/.cache/ms-playwright`，headless 直接可用
- 后端会伺服 `frontend/dist`（`_mount_spa`），UI 测试直接打后端端口即可，无需另起 vite dev server
- 原生 `confirm()` 用 `page.on("dialog", lambda d: d.accept())` 处理
- 涉及网络检测的断言给足超时，如 `expect(...).to_be_visible(timeout=120000)`
- 后端接口拿不到真实数据时（如需要有效 cookie 的功能），可以先用 `page.route("**/api/**", handler)` 拦后端、`route.fulfill()` 喂合成数据，验证前端渲染/翻页/表单预填这类逻辑——这只能算前端验证，报告时要说明没验证到真实数据
- **要真 HTTP 验证「写配置」类改动、又不想碰仓库 `config/` 时，起一个隔离配置的服务**：`create_app(run_path)` 接受配置目录（CLI 不暴露，写个 5 行 launcher 调 `uvicorn.run(create_app("/tmp/xxx"))` 即可），SPA 仍从 `PROJECT_ROOT/frontend/dist` 伺服，所以 UI 也能直接打这个端口。真机验证「Cookie 覆盖前备份」「设置页到期提醒」就是这么做的（`/tmp/cookie_api_probe.py` + `/tmp/ui_cookie_expiry.py` 打临时端口，用完删目录）
- **隔离目录里想看到中文文案就得软链一份 `locales/`**：`ln -s $PROJECT_ROOT/locales /tmp/xxx/locales`。后端文案按 `<run_path>/locales/<lang>.json` 读（`LanguageManager.load`），读不到就全走 `app/core/i18n_text.py` 的兜底英文（取不到不再崩，2026-11-24 之前是 `self._["xxx"]` 下标取值：缺语言包直接 KeyError，「停监控」静默失败、直播检测写标题崩溃表现为「检测到开播但永不开始录」）。验逻辑不用软链，验中文文案要

### 项目特有陷阱

- **抖音关注列表**（`app/core/platforms/douyin_following.py` + 前端 `/following`）：必须是**含登录态**的 douyin cookie（`sessionid` 等）。只有 `ttwid` 的公共 cookie 会被判「未登录」（`status_code` 8 / 20003），接口一律返 `err.douyinLoginRequired`；没配 cookie 返 `err.douyinCookieMissing`。验证这个功能前先确认用户已在设置页贴了有效 cookie，否则只能验错误路径。翻页按抖音约定：第一页 `source_type=2&max_time=0` 握手拿 `max_time`，之后 `source_type=1` 翻页；请求还要带**自己的** `sec_user_id`/`user_id`（来自 `/aweme/v1/web/user/profile/self/`），只带 cookie 会返回空列表
- **关注列表翻页游标是上一页的 `min_time`，不是 `max_time`**（2026-10-21 用一个 429 关注的账号全量翻完验证）：响应里 `max_time`/`min_time` 是本页时间窗的上下界，下一页要传的 `max_time=上一页的 min_time`；原样回传上一页的 `max_time` 只会得到同一窗口整体后移一位的**重叠**数据（表现为「翻页后的人跟上一页几乎一样，只有第 1 个不同」）。另外 `min_time` 缺失/为 0 时必须置 `exhausted`，否则游标 0 会在 `/following?page=999` 这类手改参数下原地死循环。`FollowingStore.following_page` 单次请求最多翻 `FOLLOWING_WALK_MAX` 页（游标链只能顺序翻，不封顶会一个请求打几十上百次接口、把平台节奏门的风控预算吃干）
- **推荐直播（`live.douyin.com/webcast/feed/`）的三个坑**（`app/core/platforms/douyin_live_feed.py`，2026-10-26 真机验）：①`source_key` 必须是 `web_homepage_hot_web_live_card`，写 `drawer_hot_live` 之类会 `status_code:0` 但 `data` 空（静默失败，极易误判成「要登录」）；②**完全不带 Cookie 会被 444 空响应拒答**，匿名必须先拿一条 ttwid（`GET https://live.douyin.com/` 的 Set-Cookie，内存缓存 6h，失败换一条重试），但**不需要 a_bogus**；③**没有真分页**（`extra.max_time` 是服务器当前毫秒时间戳，回传只得重叠数据，一页固定 20 条不看 `count`），只能「换一批」。带登录 Cookie 时强个性化（同一账号连拉两批重叠 0/20、每批全新，与匿名热门榜完全不同的池），Cookie 失效不报错而是自动退回热门榜（`extra.user_extra_info` 落回 `revenue_user_label:-5 / life_layer_2:-1` 哨兵值）——所以「关注」页的推荐 tab 无需「Cookie 失效」分支，也因此**没登录也能用**
- **抖音「取关」别再说「封死」**：2026-10 曾因直连 `POST /aweme/v1/web/commit/follow/user/` 返回 **403 空 body** 而结论为「平台封死写接口」，2026-10-27 复查 GitHub 后推翻——真正缺的是 **`x-secsdk-web-signature`**（Argus 的拒绝理由就是 `403 Blocked by ArgusSecurityPlugin Uifid Not Found`），而它就是一句 `md5(f"{uifid}_{ts}_A96D855A08C0A9707F8BEF0D9A527E4E_{canonical_query}")`，纯 `hashlib` 即可，不需要浏览器/`cryptography`。服务端真取关需要拼齐：secsdk 签名 + `a_bogus`（含 body）+ 真 `msToken`（生产 cookie 里**没有**，需 mssdk 铸）+ `x-secsdk-csrf-token` + `bd-ticket-guard-client-data`（总 `/passport/ticket_guard/get_client_cert/` 实时拉服务端证书，纯 Python 只需 `ecdsa` 包）+ `x-tt-session-dtrait` + `curl_cffi` 的 TLS 指纹；成本半天到一天，属易腐资产。参考实现：`cv-cat/DouYin_Spider`（utils/secsdk_web_sign.py、bd_ticket.py、dtrait.py、mstoken.py）、`Evil0ctal/Douyin_TikTok_Download_API`（signing/native/websign.py）、`3441293738/creatorhub`（`set_follow_state()` 真实现了直连取关）、`ZhangYukwiver/DouyinDataReview`（directWrites.mjs）。注意 `type` 枚举两家不一致（0 vs 2 为取关），要实测。**但 2026-11-24 换后端域名实测通了，上面这套全都不用拼**：走创作者后台 `https://creator.douyin.com/aweme/v1/creator/relation/following/{list,cancel,create}/`，用现有扫码登录的持久 profile 在**页面上下文** `fetch`——读接口连 `a_bogus`/`msToken`/csrf 头都不验（删了照样 200），写接口 httpx 直连会 403（TLB 边缘拦 TLS 指纹）、页面内 fetch 必须带跟 list 一致的全套 device query，**否则 `status_code:0` 却静默 no-op**（真机踩过）。真机已验证 cancel/create 双向生效且不打挂会话，详见 `docs/douyin-unfollow.md` §8。**2026-11-25 已接进产品**：`POST /api/douyin/following/unfollow {sec_uid,nickname?,avatar?}` → `app/core/platforms/douyin_write.py`（常驻 CreatorSession：复用持久 profile + 抓到的 list query + 写前 1.5s 节奏 + 写后回读主页按钮）。生产真机验过两轮（HTTP 直调 29.6s 冷启/6.9s 热、UI 点击 4/4）：`verified:true` 才代表真取关，关注总数两侧（www 408/creator 408）一致回落。creator 关注列表**没有 uid/sec_uid**，只能按头像 ID `aweme-avatar/<key>` 匹配（www 是完整 URL、creator 是相对路径，取共同段），昵称只做兜底；扫码登录与取关共用同一份 Chrome profile（单例锁），两边互相要先关对方（`reset_session` / 409 `err.douyinLoginInProgress`）
- **关注列表给未开播的人加监控用短号拼地址**（2026-10-21 验 4/4）：`https://live.douyin.com/{short_id}`（无短号回落到 `unique_id`）实测能解析回同一个主播，所以点「添加监控」不必等对方开播。关注列表接口本身**不给** `room_id`，「在播」只能靠 `/webcast/web/feed/follow/` 的返回按 `sec_uid` join；该接口 `tag_name` 在 **item 层**（且常为空字符串），在播房间 `room.status=0`，与 `room/enter` 里 `4=未开播` 不是同一套枚举，别照搬判据
- **Tabs + 自定义 display 类**：`TabsContent` 只靠 Radix 的 `hidden` 属性隐藏非激活面板，而 `hidden` 会被任何 `display` 声明覆盖——内容区里写了 `flex`/`block` 就必须再带 `data-[state=inactive]:hidden`，否则隐藏面板仍占 flex 空间（表现为页面中部一大块空白）

- **B 站上传限流按 `pre_upload` 计，不按稿件计**（2026-10-28 生产取证）：`upload_jobs.message` 里存着 biliup 原始输出，48 条已完成任务逐条数——`pre_upload` 次数**恒等于文件数**（5P→5 次、1P→1 次），`Web 接口投稿成功` 恒为 1 次。源码上调：`crates/biliup-cli/src/uploader.rs:545` 在 `for` 循环里逐文件 `line.pre_upload()`，循环结束才 `submit_by_web()`；每个文件必须单独拿上传 token，无法批量。所以 406「您上传视频过快」一单多P 与一单一P **完全等价**（甚至更危险：5 次 pre_upload 挤在 1 分钟内），而 21564/21566「投稿过于频繁」才按稿件数算。据此 `uploads.min_interval_seconds`（默认 1800）是**每个文件/分P** 的间隔，`upload_channels.pacing_until = claim 时刻 + 文件数 × interval`，`uploads.max_pages_per_job`（默认 5，生产实测 5 次连发安全）给一单封顶、超出切多稿。事故边界实测：13 次 pre_upload / 13 分钟 → 406；406 后 15 分钟手动恢复即可成功（窗口不长）。
- **跨 event loop**：平台信号量（`platform_semaphores`）绑定在后台监控线程的 loop；FastAPI 端点里不能直接 await 这些 asyncio 原语（会报 `bound to a different event loop`）。需 `services.run_coro(coro)` 提交到后台 loop，再 `asyncio.wrap_future(fut)` 等结果（参考 `app/server/routers/recordings.py` 的 check-validity 端点）
- **上传任务的暂停/删除只能作用于非 `uploading` 的行**（`app/core/upload/manager.py` 的 `pause`/`delete`，路由 `/api/uploads/{id}/pause|resume|DELETE`）：正在跑 biliup 时杀进程会得到「不知道投没投成功」的半截稿件，所以后端一律 409 `err.uploadJobBusy`（前端此时连按钮都不渲染）。`paused` 必须同时进 `_ACTIVE_STATUSES`（否则同一文件重新入队会多排一条）和 `_prune_jobs` 的排除名单（否则超 `MAX_JOBS` 时手动暂停的任务会被清掉），单测 `test_pause_resume_and_delete_job` / `test_prune_jobs_keeps_paused_tasks` 守着。删除只删队列记录，不删磁盘视频。注意 `settings.uploadResume` 是**渠道级**「恢复上传」（限流冷却后用），行级按钮用的是 `settings.uploadJobResume`，别混
- **队列级暂停是 `upload_channels.status='paused'`，不是 `uploads.enabled`**：`uploads.enabled` 只挡「识别后自动入队」（`manager.py` 的 `enqueue_pose_outputs`），调度线程 `_run()` 压根不看它——想停投递只能停渠道。`POST /api/uploads/channels/{provider}/pause` 置 `paused`，`_next_job()` 的 `channel_status='active'` 判断天然生效；`paused` 与自动冷却 `cooling` 的区别是**不会自己到期**。从 `paused` 恢复时**不清节奏门**（`last_attempt_at`/`pacing_until` 保留），否则暂停前刚投过一单，一点「继续」就又撞 406；从 `cooling`/`blocked_auth` 恢复才清零
- **投递前必须查文件还在不在**（`manager._files_on_disk`，在 `_process` 里先于 `provider.upload` 跑）：手动删了视频不能让 biliup 报错烧光 5 次重试。三种分支——部分缺失→缩成剩下的分P 继续投（`files_json` 就地改小）、全缺但目录还在→直接 `failed`（`file(s) deleted from disk`，重试没意义）、全缺且目录也没了→当存储没挂上（NAS 掉线），放回 `retrying` 且 `next_attempt_at=now+900`，**两种都要把领任务时 +1 的 attempts 退回**。单测 `test_partially_deleted_files_upload_the_rest` / `test_all_files_deleted_fails_fast_without_burning_retries` / `test_storage_unavailable_releases_pacing_too` / `test_unmounted_storage_keeps_job_retrying` 守着。**这两种本地原因（文件被删 / 存储掉线）还要把节奏门额度还回去**（`manager._release_gate`）：`_next_job` 领任务时已按文件数预扣 `last_attempt_at/pacing_until`（每文件一个 `min_interval_seconds`），可这一单根本没发请求——不归还下一单就白等 30 分钟，表现成「跳过没生效」。归还的是**领取前**的快照（候选行带 `channel_last_at/channel_pacing_until/channel_last_files`，缺失按 0），上一单真实节奏不受影响（能领到这单说明上个窗口早过了）。隔离实例真机验过：A 文件删掉 → 2.5s 内 `failed: file(s) deleted from disk`、attempts 归 0，紧接 B 单立刻被领取（不是 1800s 后）；对照「平台错误」分支（cookie 缺失 → blocked_auth）`pacing_until` 仍 = `last_attempt_at + 1800`
- **别在 `async def` 端点里做阻塞 I/O**：整个 API 跑在单个事件循环上，一处阻塞 = 整个 WebUI 冻住到那个请求返回。踩过的坑：提交人体识别任务时 `os.walk` 走 NAS 共享 + 逐个文件 `fuser` 子进程 + 无句柄工具时每个文件 `time.sleep(2)` 采样 mtime，提交一个目录能把 WebUI 卡死几十秒（`filter_ready` 现在批量共享一轮采样，端点整段丢 `asyncio.to_thread`）。同类：`manager.stop()` 等子进程退出最多 13s、`media_service.stats` 递归统计录制目录。判断标准：文件系统递归、子进程、`sleep`、等进程退出，一律 `await asyncio.to_thread(...)`。`tests/test_pose_submit_nonblocking.py` 用「处理器执行期间事件循环还能推进多少次心跳」守着这条线

- **人体识别「没切出片段」绝不能删原视频**（2026-11-25 复盘，`app/core/pose/video_processor.py` 的 `process_video_file`）：`if self.delete_original_video: safe_remove_file(video_path)` 原来是**无条件**的，而全片无正例 / CLIP 整段拒绝（`skip_clipping`）/ 用户中途停止都会让 `clip_paths` 为空 → 原视频照删、产物 0 字节，整段录制真没了。证据不在日志里而在 `config/analytics/analytics_*.json` 的 `daily.<date>.t.<rec_id>` 数组：下标 9 `T_POSE_OUT`（产物字节）与 10 `T_POSE_DEL`（删掉的原视频字节），`del>0 && out==0` 就是被清零的那批——11 月有 **59 条**（最大 2.3GB / 2.4 小时），「兔子」2026-11-25 23:07~23:52 那 45 分钟 306MB 就是其中之一（`[1, 2719.1, 2, 306751859, 1, 0, 0, 233, 0, 0, 306751859]`）。当「删不删原视频」的定版规则（2026-12-10，用户明确要求「未产出任何片段就该自动删除」）：`delete_original_video`（设置页「处理后删除原视频」）打开时，只要这段**扫过**（`scanned = saved > 0 and not stopped`）且**没产出任何片段**就删——① 切出片段 → 删；② 整段一个人物区间都没有（`check_person` 全未命中，坐着打游戏/聊天）→ 删；③ 命中了人但区间都短于 `min_segment_seconds` / CLIP 整段拒绝 → **也删**（跑完一轮什么都不剩，留着白占盘：2026-12-10「臀线比发际线高」30 分钟 404MB 只捞到两个 9.96 秒区间）；想留就打开 `pose_detection.keep_original_when_empty`（设置页「没产出片段时保留原视频」，**默认关 = 删**）。不删的只剩「没判定」的情形：用户中途停止、读不出帧（`saved=0`）、以及 `clip_video` ffmpeg 报错（`self._clip_failed`，故障删了就真没了）。`tests/test_pose_keep_original.py` 八条单测守着（无人删 / 停止留 / 读不出留 / CLIP 拒绝删 / 区间太短删 / 切割失败留 / 保留开关留 / 有片段删）。真机验过：把「辣椒爱健身小号_2026-12-05_20-48-06_004.mp4」（156MB、10分31秒）拷到本地、用容器里同一份 `yolov8n-pose.pt` 跑 `process_video_file`：64 采样帧、0 区间 → `del_bytes=156645630`、文件消失。**推论**：`pose_filter=standing` 下「坐姿/躺姿/不露全身」全算「无人」，这类主播的整场录制会被删光——不想删就把过滤改成 `none`。另一个推论：录制分析里 `del>0 && out==0` 不再等于「被清村」，要看 `logs/pose_tasks/<task>/task.log` 的 `segments`（0 = 无人主动删，>0 而 `output_bytes:0` 才是异常）。**排查「这个主播怎么没产出片段」先看 `logs/pose_tasks/<task>/task.log` 而不是容器日志**：2026-12-05「辣椒爱健身小号」那 5 个 30 分钟文件（含 400MB×4）全 0 区间、`segments:0`、`deleted_bytes:0`，任务确实跑了（788 采样帧）；在生产容器里用同参数跑推理抽帧复现：`boxes=1`、conf 0.76~0.95、框占比 **0.65**（远高于 `person_min_ratio=0.2`），但 `is_standing()` 返回 **None** —— 那晚不是健身课而是坐着抱平板打王者、腿/膝在画面外，关键点凑不齐（`shoulder/hip/knee` 任一中点缺失即 None），而 `check_person` 把「判不了」当不命中（`detector.py` 的 `standing is None` 分支），于是每帧都 False。想「有人就留」只能改 `pose_filter=none`（全局生效）；纯聊天/游戏场次建议任务级 `pose_enabled=false`，省掉每分钟一轮的空跑
- **抖音风控**：实测阈值约 90 次/分钟/IP+cookie（2026-09 生产日志：每轮前 ~90 个请求全成功、之后全部返回风控页 → handler 内 `JSONDecodeError`）。对策：`_platform_slot` 平台节奏门（`monitor_platform_min_interval_seconds` 默认 2s，监控与有效性检测共享预算）+ 批量检测走后端缓存（`config/room_validity.json`，失效永久跳过、有效 6h TTL、error 必重检、URL 变更视为未检）+ 单次请求 limit 条数分批（前端按 pending 循环拉取、批间隔 2s）+ 每条随机抖动（0.3–0.8s）；cookie 未配置时 streamget 用内置公共 ttwid（写死在库里，共享且有寿命），量大易风控，可建议用户在设置里配置含 `ttwid=` 的完整 cookie
- **handler 异常被吞**：所有平台 handler 的 `get_stream_info` 被 `@trace_error_decorator` 包裹，异常时返回 `[]`，上层拿不到异常细节。需要区分错误原因（如"房间不存在"vs"网络失败"）时绕过 handler 直接调 streamget 原始接口（参考 `app/core/platforms/room_validity.py`，用 `process_data=False` 拿原始 JSON 看 `status_code`）
- **Cookie 登录态寿命只能从 `sid_guard` 读，而且真实串里它是 URL 编码的**：抖音网页登录态唯一带寿命的字段是 `sid_guard=<sessionid>|<issue_ts>|<ttl_seconds>|<http-date>`，但浏览器/插件复制出来的 cookie 串把 `|` 写成 `%7C`、日期里的空格写成 `+`（**生产那份就是**）——解析前必须 `urllib.parse.unquote`，只认裸 `|` 会把真 cookie 判成 `unknown`（2026-10 真机验证抓到的 bug，单测用裸 `|` 写所以没暴露）。实测寿命 60.0 天（`ttl_seconds=5184000`）；`bd_ticket_guard_*` 那两三个同名前缀字段不带寿命，别抓错
- **Playwright 同步对象必须独占一条线程，`asyncio.to_thread` 会 500**（2026-11-27 生产取证）：取关端点线上偶发 `greenlet.error: Cannot switch to a different thread`——`sync_playwright()` 起的 dispatcher greenlet 绑死在创建它的线程，而 `to_thread` 按默认池派发，下一次可能落另一条线程。`_SESSION_LOCK` 是 RLock，只护"谁创建会话"、不护"在哪条线程用"。修法：`app/core/platforms/browser_thread.py` 的单线程执行器（`run_sync`/`run_async`），所有同步浏览器调用（取关/关注/`reset_session`）都走它；`CreatorSession._launch()` 记 `threading.get_ident()`，`_ensure_page()` 开头校验，跨线程就 `close()` 重建自愈
- **抖音关注列表搜索只能本地过滤**（`GET /api/douyin/following?q=`）：抖音没有搜关注的人的接口，实现是「已拉取页里过滤 + 没找够就继续翻游标链」，每次请求最多再翻 `FOLLOWING_WALK_MAX` 页（吃平台节奏预算）。因此 `matched_total` **只统计已翻过的页**，`has_more=true` 时前端显示 `N+ 人`，翻到底才精确。反过来的「关注」写操作不能走接口（www 侧要 Argus `x-secsdk-web-signature`，缺了 403），只能开对方主页点 `[data-e2e="user-info-follow-btn"]` 再回读文案
- **Cookie 覆盖前三重保护（`config/backups/`）**：`ConfigManager.save_cookies_config` 是唯一写 `config/cookies.json` 的出口（设置页 PUT / 扫码回填 / 初始化都走它），覆盖前先备份上一份、原子写、按文件名时间戳保留最近 5 份（名字带毫秒后缀，别退回秒级——同秒两次写入会撞名互相覆盖）。**只有「当前内容里至少有一个非空 Cookie」才备份**，否则一次误写空值会把好备份轮换掉，备份等于没做（有单测守着）。备份目录绝不能进仓库（`.gitignore` 有 `/config/backups/`），生产上确实丢过一次有效 Cookie，只能靠别处捞回来
- **自动上传分渠道（B 站 / 抖音），三层开关别混**：`uploads.enabled` 是总闸（关掉谁都不投）、`uploads.providers.<p>.enabled` 是渠道闸（关掉只不领该渠道新任务，队列原样保留、正在投的那单跑完）、运行态 `upload_channels.status='paused'` 是手动暂停（不自动到期）。节奏 `providers.<p>.min_interval_seconds` 是**稀疏覆盖**：不写=跟随全局，设置页「跟随全局（N 分钟）」按钮走 `resetKey` 删覆盖键，而不是把全局值写回渠道（写回就变成「显式设成和默认一样」，以后改全局不会跟随）。分P 上限也按渠道算：`_max_pages(provider)` 看 provider 的 `supports_multi_parts`，抖音为 False 时恒为 1（一视频一作品），B 站才用 `max_pages_per_job`
- **抖音投稿（`providers/douyin.py`）走创作者中心网页自动化，判定坑**：①`_looks_like_standard_mp4` 不能只看「前 1MB 有没有 moov 字样」——直录 mp4 用 `+empty_moov` 写的是**空壳 moov**，真轨道信息在 moof 分片里，会误判成标准 mp4 上传后才失败；正确做法是按顶层 atom 走一遍，见 `moof` 直接拒（`ffmpeg -i in.mp4 -c copy -movflags +faststart out.mp4` 可无损重封装）；②`detect_rate_limit` 把「滑块/短信验证」也算风控（否则纯滑块提示会一路走到超时，把失败算进 `attempts` 而不是冷却渠道），但调用前必须**先判 `detect_auth`**，否则登录框里的「验证码登录」会被误判成风控；③`_FAILURE_MARKERS` 长词在前（「视频上传失败」要先于「上传失败」命中）；④DOM 改版频繁，每处选择器都给 2–3 个候选；⑤默认必须投成「仅自己可见」并回读 `input.checked`，点「发布」在抖音侧就是公开；⑥**成功/失败只认 toast 回执**（`_toast_text` 抓 `[class*=toast]`/`[role=alert]` 一类节点）：整页 `innerText` 里有 1.5MB 前端源码，加上编辑页常驻的「添加音乐 / 重新上传」「点击发布后，如作品还在上传中…」「视频发布成功后…」条款，全会变成假信号，`_body_text` 必须先剥 `script/style/noscript/template`；判成功 = toast「发布成功」或 URL 跳 `/content/manage`，判上传完成 = toast「上传成功」（兜底 `<video>.duration>0` 且「检测中」消失），**绝不能把「重新上传」放进 `_FAILURE_MARKERS`**（音乐区块常驻）；⑦「服务器/网络开小差了，请稍后再试～」是平台抖动不是限流，`detect_transient` 必须**先于** `detect_rate_limit` 判，否则一次抖动就把渠道冻 6 小时；⑧**内容管理页拿不到作品 ID**：`/creator-micro/content/manage` 约 18s 才渲染出「作品 (N)」列表，但 DOM 里没有任何 `/video/<id>` 链接、点卡片也不跳详情，所以 `remote_id` 恒为 `None`（想核验发布结果只能靠发布后的 toast，别去抓这个页面）
- **「登录失效」不能只靠用户手点「继续队列」才消失**（2026-10-30 生产：21:03 重新扫码登录成功、cookie 已生效，徽章仍挂「登录失效」且队列一单不领）。渠道 `blocked_auth` 的解除点有两个，缺一个就会留下永久假警报：`PUT /api/settings/cookies`（`_resume_channels_with_new_cookies`，只对「值变了且非空」的渠道触发，清空 cookie 不算恢复）与 `_apply_login_cookie`（扫码登录）都要调 `manager.on_credentials_updated(provider)`；它只在 `status='blocked_auth'` 时动作，手动 `paused` / `cooling` 不碰
- **`_verify_published()` 与投递路径必须同一套指纹**：只补 `add_cookies` 而不 `context.add_init_script(_INIT_SCRIPT)`，会被抖音判自动化踢回登录页，表现是「每条都等满 180s 超时 → 全部 False」（2026-10-30 生产三条全 false 即此因）。修好后 84MB 那单核验 **9.9s 命中**。等待条件也不能只等「作品」二字（导航栏就有），要 `作品 (\d+)` 正则 + 列表文案（`没有更多作品`/`私密`/`公开`/`暂`）；超时前先用 `_is_login_wall()`（URL 含 login/passport 或正文含「扫码登录」等）区分「被踢登录」和「真的没这条」
- **抖音投稿重封装（实测 2026-10-30）**：直录的 `_merged.mp4` 不是标准 mp4（典型 atom 序列 `ftyp/free/mdat/moov`，moov 在 80MB 的 mdat **后面**；更坏的分片式还会带 `moof`），抖音解不了。`DouyinProvider.upload()` 现在在结构校验前先 `remux_to_standard_mp4()`：`ffmpeg -y -v error -i in.mp4 -c copy -movflags +faststart out.mp4`，实测 41.1MB/101.66s **0.7s**、84.0MB **3.6s**，体积/时长/编码（h264 1088x1920 + aac）全不变，atom 变成 `ftyp/moov/free/mdat`。产物写在**源文件同目录**（`<stem>.faststart.mp4`，同一个卷，不在 /tmp 堆几百 MB），投递完 `finally` 里删掉；投递失败会留着，下一轮按 mtime+结构命中就**直接复用不重拷**。不能靠这个文件名判断是不是重封装过——校验一律走 `looks_like_standard_mp4()`。走完整 `DouyinProvider.upload()` 端到端实测 **82.8s**（提交文件 t+0 → 编辑页 30s → 可见性回读 t+45s → 发布完成 t+63s），重封装后的文件能真发出去。这套临时文件不会被人体识别扫描当成新视频入队（`enqueue_pose_outputs` 只认 pose 的 `summary.output_files`）
- **抖音扫码登录慢在哪（2026-10-27 拆解，74s → 29s）**：`PlaywrightDriver` 用真浏览器打开抖音、点「登录」再读二维码 `data:` URL。生产容器（4C / loadavg 2.5 / 广州电信出口）实测三段：`goto` 6s、**等「登录」入口渲染出来 ~25s**、**点开登录框到出码再 ~44s**。后两段都是抖音前端自己的开销：登录框要从 `yhgfb-cn-static.com`、`douyin-pc-web.douyinstatic.com` 现拉 secure-consumer-sdk / uc-secure-dtrait-core / rc-verifycenter/@latest 等一堆风控 JS，再打 `/passport/web/challenge/` 才给 `get_qrcode`。两个改法（都已落地）：① `launch_persistent_context` 用 `config/douyin_login_profile` 复用 HTTP 缓存（省 ~17s，只读挂载失败会自动退回无缓存模式）；② 入口页从首页换成 `https://www.douyin.com/user/self`（播放器 chunk 少，登录按钮早 6s 出现，打不开回落首页）。另外去掉了 goto 后的固定 3s sleep（改成立刻轮询点登录）。**profile 目录存着登录态 Cookie，和 cookies.json 一个等级**：`/config/douyin_login_profile/` 已进 `.gitignore`，且每次 `open()` 先 `clear_cookies()`——不清的话上次的会话会让页面不显示「登录」入口，扫码流程直接判「找不到登录入口」
- **`GET /api/douyin/cookie` 不走 `require_cookie`**：它必须在**没有登录态**（也就是最该提醒续期的时刻）也能返回 `state`，所以只解析本地 cookie 串、不打抖音接口；解析不出来一律 `unknown`（用户可能只填 ttwid / 手改过），只有真的空值才是 `missing`。前端日期用 `formatDate(ts, lang)`（`frontend/src/i18n/index.ts`）：默认的 `toLocaleDateString()` 跟浏览器语言走，中文界面会被渲染成 `12/20/2026`
- **MP4 直录不是「强杀也安全」**：ffmpeg 录制用 `-f segment -segment_format mp4` + `-movflags +frag_keyframe+empty_moov+faststart+delay_moov`（见 `app/core/media/ffmpeg_builders/video/mp4.py`）。**只有优雅收尾（SIGINT / 分段正常关闭）才会写 moov**——2026-11-24 用生产同款参数 lavfi 复现：SIGINT 停的产物是 `ftyp/free/mdat/moov`（ffprobe 可读、时长正常）；`kill -9` 的产物只有 `ftyp/free/mdat`，ffprobe 报 `moov atom not found`，而且**既没有 moof 也没有文件尾 moov，无法修复**（`delay_moov` 把 moov 推迟到收尾，`empty_moov` 在这条路子上不起作用）。生产取证一致：2026-11-23 重建容器强杀的两条录制（200MB / 420MB）全是 `ftyp/free/mdat...`，不可播。所以「容器 stop 会损坏在录文件」不是理论风险，是必然（旧记录里「SIGKILL 也保留头部 moov」已被推翻）。另外时长元数据不可靠（5s 内容 ffprobe 报 480s，2s 分段报 16.7s），专用播放器进度条/Seek 会怪。转标准 mp4：`ffmpeg -i in.mp4 -c copy -movflags +faststart out.mp4` 无损重封装（秒级，但也救不了没 moov 的文件）；mp4 直录目前没有录制后 remux，remux 仅存在于 ts→mp4 转码路径
- **Playwright Chromium 无 H.264/AAC 解码器**：无系统 Chrome 时，headless Chromium 对**任何** h264 mp4（含正常封装）都报 MediaError code 4 / readyState=0——浏览器端"能否播放"验证完全失效，不可据此断定容器损坏。可播性结论必须真机（iOS Safari）或带专有解码器的 Chrome（channel="chrome"）。2026-09 之前"浏览器直接播放会卡死"的记录即受此污染，待真机复核
  - **但 MSE 路径例外（2026-09 实测）**：抖音直播 flv 经 mpegts.js 灌进 MSE 后，headless Chromium 里 `readyState=4`、`currentTime` 正常推进、`videoWidth/Height=1088x1920`、截图有画面——**flv/MSE 的"能不能播"可以在 headless 里真验**（`/tmp/ui_live_player.py` Phase A 就是靠这个断言"真出画面"）。raw mp4 直连 `<video src>` 仍然验不了
- **内嵌直播播放器**（`frontend/src/components/live-player-dialog.tsx`，关注页卡片上的「播放」）踩过的坑：
  - `canPlayType("application/vnd.apple.mpegurl")` 在**桌面 Chromium 回非空**（"maybe"），但把 m3u8 灌进 `<video>` 只会永远黑屏（没引 hls.js）。判"能否原生播 hls"必须 UA 门：iOS（含 iOS 版 Chrome/Firefox，都是 WebKit）/ 桌面 Safari / Android Chrome 才算；桌面 Chromium/Edge/Firefox 一律算不支持 → 给"H.265 房间去抖音看"兜底
  - **死链、CDN 卡住、编码不支持都不触发 `error` 事件**：mpegts.js 对 404 只打 console（`[IOController] Loader error`），video 可能永远 `readyState<3` 且无 error。必须有起播看门狗（15s 未 `readyState>=3` → 重取一次，再 15s → 失败兜底）。判"起来了"用 `readyState>=3`，**别用 `!paused`**（用户手动暂停会被误判成失败）
  - **自动重取预算不能随"地址变化"复位**：把计数器清零写在 `useEffect(..., [playUrl])` 里 = 新地址→预算清零→又失败→又重取，每 15s 无限循环。预算只按房间（`webRid`）复位，用户点「重试」是显式动作另行复位。回归：mock 每次重取都返回**不同**地址，断言请求数封顶
  - **同地址重试必须重建播放器**：装载 effect 只依赖 `playUrl` 时，重试拿到同一个地址 → effect 不重跑 → mpegts 实例停在失败态 → 界面永远"加载中"。用 react-query 的 `dataUpdatedAt`（每次取数成功都会变）同时进装载 effect 与看门狗依赖
  - **兜底面板的按钮会被底部工具栏盖住**：`.player-stagebar` 是 `z-10`、失败/未开播面板没设 z-index → 用户点不动「重试」（Playwright 报 `intercepts pointer events`）。失败/未开播这类阻塞态下要收起底部工具栏
  - **竖屏直播别用固定宽舞台**：`max-w-4xl` 舞台里放 9:16 直播 → 两边各留 ~250px 黑边。用 `loadedmetadata`/`resize` 量 `<video>` 的真实盒子宽度回写给舞台（移动端 `≤640px` 走铺满视口的沉浸布局，不参与这个联动）
  - **「加载中…」覆盖层只能看「媒体就绪」（`readyState>=3`，canplay/playing 置 `ready`），不能用 `playing`**：
    `playing` 会被用户点暂停、直播流结束、移动端自动播放被拦（点「播放」后才起 effect，手势可能已失效）
    打成 false，原本 `!playing` 的覆盖层就又盖回来——表现是「视频有画面/我点了暂停，却一直转圈写加载中」
    （2026-12-15 用户反馈：点播放后、点一下画面暂停，仍显示加载中）。改成 `hasSource && !ready && !failed` 后，
    缓冲阶段照样显示、暂停/播完/被拦都不再出现，桌面+移动模拟各验过「打开瞬间有 → 起播/暂停/继续/播完都没有」。
  - 播放直链**不需要后端代理**：抖音 CDN 回 `access-control-allow-origin: *`，签名无 IP 字段（7 天有效），只需把直链 http 升级成 https 防反代部署的 mixed content
  - **「关注在播」列表已自带可直用直链，推荐流不带（2026-10-30 真机实测）**：`webcast/web/feed/follow` 的 `room.stream_url.live_core_sdk_data.pull_data.stream_data`（**JSON 字符串**）里 `main.flv` 就挂着 h264 全画质签名直链（实测 1088x1920，与 room enter 的 `quality=OD` 同档、https + CORS 可用），`extract_direct_play()`（`douyin_following.py`）挑 h264 里码率最高的一档塞进 room 的 `play_url/playback/quality/codec/expire_at`，前端 `live-player-dialog.tsx` 有直链就直接播、**不发 `/douyin/live/stream`**（实测 0 请求），失败了才回落取流接口。推荐流（`webcast/feed`）虽然也带 `stream_url`，但 20/20 房间主画质全是 h265，唯一 h264 变体只有 240x423，`support_h265=0`/`codec_support=h264` 协商也改不动 → **推荐流必须继续走 `/live/stream`**
  - **直链里的 `expire` 是十六进制**（`expire=6aed544d` → 2026-11-06），按十进制解析恒为 0（`_expire_at()` 两种都认）；`ao` 档是纯音频（`only_audio=1`），不能当播放地址
  - **headless 验 flv 直链时夹具必须带音轨**：播放器 `mpegts.createPlayer(..., {hasAudio: true})` 是硬编码的，拿纯视频 flv（`ffmpeg -f lavfi -i testsrc`）会建 audio SourceBuffer 失败 → `MediaSource onSourceEnded` 后 `readyState` 永远是 0、`videoWidth` 0（很像「编解码器不支持」的假象）。夹具要 `-f lavfi -i anullsrc ... -c:a aac`
- **「每日定时监听」（`scheduled_recording` + `scheduled_start_time` + `monitor_hours`）到底是什么**：这是**检查窗口**，不是「到点开录/到点停录」——`_check_if_live_impl` 在真正检测前把当前时间和各窗口比对，不在窗口内就 `status_info=NOT_IN_SCHEDULED_CHECK`、直接 return（不发平台请求）。所以窗口外 = 不开新的录，**并且窗口结束时正在录的会在下一次检查被自动停掉**（`stop_recording(manually_stopped=True)`，状态压回 `NOT_IN_SCHEDULED_CHECK`）。这个窗口判断**必须放在 `_check_if_live_impl` 开头那两个 `is_recording` / `active_recorders` 早退之前**——2026-11-25 生产踩过：「兔子」23:07 开录（当时还没配定时），用户 23:38 给它配了 `07:00~20:00`，到 23:42 还在录，因为录制中每次检查都在 `is_recording` 早退就返回了，永远走不到窗口判断。同一坑的推论：**改定时配置不会立刻生效**，要等下一次检查（默认 180s 一轮）。窗口默认值：界面新建/勾上没有历史配置时给一段 `07:00~21:00`（`DEFAULT_WINDOW`），而**定时没勾时整段跳过校验也不写窗口**（`scheduled_start_time`/`monitor_hours` 存 None），否则会留一份看不见的配置被后端当真。数据形状：`scheduled_start_time="18:30:00,21:00:00"`、`monitor_hours="2,1.5"` 按索引配对 → `["18:30:00~20:30:00","21:00:00~22:30:00"]`；`monitor_hours` 支持小数、`is_current_time_within_range` 支持跨零点（`23:00:00~02:00:00`）；**界面填的是「开始 ~ 结束」，存的仍是时长**：`frontend/src/lib/schedule.ts` 负责互转（载入 `end = start + hours`、保存 `hours = end - start`，结束早于开始按次日算，如 23:00~02:00 = 3h；往返精确到秒，所以 `monitor_hours` 可能出现 `1.333333` 这种值，别当脏数据），**不要**再加一个 `scheduled_end_time` 字段——同一段时间两种表示，迟早互相打架。**段数后端无限制**（`get_scheduled_time_range` 遍历所有逗号分隔对，任意一段命中即算在窗口内），限制只在前端：界面支持 1~8 段可增删（`MAX_SCHEDULE_WINDOWS`，默认 1 段、删到只剩一行时留空行不整块消失），表单里是 `schedule_windows: {start,end}[]` 数组、保存时 map 成逗号串。曾有一个坑：UI 只认两段时，在界面打开 API 直配了 5 段的任务再保存，第 3 段以后会被静默丢掉（表单不认识就不拼进 payload），现在数组化后全量还原、不截断。开始=结束等于不监控（后端 `end < start` 才按跨天判，相等永远不命中），前端直接拦并提示。顺带两个坑：`Label` 原来没绑 `htmlFor`，点「每日定时监听」文字勾不上（只能点小方框），已修；`PUT /api/recordings/{id}` 原来**不重算** `scheduled_time_range`（只有 create 和监控检查会重算），改完定时配置的返回里还是上一次的窗口，现在改这三个字段就会重算。两个已修的坑：① 开始时间**不带秒**（`18:30`，API 直传/手改常见）原来会拼出 `18:30~20:30:00` 让 `strptime` 抛 ValueError，检测协程整个挂掉、任务永远停在「检测中」——现在 `utils.normalize_time_str()` 统一补秒；② 勾了定时却**没配出有效窗口**（没填开始时间、时间写坏）原来也判「不在窗口」→ 任务静默再也不检测，现在 `RecordingManager.is_in_scheduled_window()` **fail open**（没窗口就当一直监控，坏窗口串跳过并 warning）。窗口外期间卡片 state 是 `stopped`（UI 显示「未监控」），别据此以为监控被关了
- **定时窗口能不能停掉「已经录着的」，实际靠 `check_all_live_status` 里的逐轮守卫，不是靠 `_check_if_live_impl` 开头那段**（2026-12-05 生产 / 2026-12-06 修复）：「辣椒爱健身小号」配 `07:00~21:00`，20:48 开录、分段 21:18/21:48/22:18/22:48 全在窗口外，一路录到 22:58 主播下播。60 条监控里只有它会撞上，机理是**录制中没人调窗口判断**：①主循环 `for recording in self.recordings: if not recording.monitor_status or recording.is_recording: continue` 把录制中任务整轮跳过；②录制期唯一周期复查 `StreamManager.recheck_live_status()` 对 douyin/tiktok 直接 return（`is_flv_preferred_platform`），抖音一开录只有 ffmpeg 读到流结束会停。所以 11-25 那个「窗口判断提到 `is_recording` 早退之前」只解决了函数**内部**顺序，调用方根本不调等于没修。现在窗口判断抽成 `RecordingManager._enforce_scheduled_window()`（纯本地时间计算，零平台请求），两个调用点共用：`_check_if_live_impl` 开头 + 逐轮调度里「录制中且 `scheduled_recording`」的任务。隔离实例真机（真实在播房间、`loop_time_seconds=30`）验过：窗口 11:09:56~11:13:56，11:11:06 开录，11:14:26 停录、产物 mp4 ffprobe 可读 208s、状态 `NOT_IN_SCHEDULED_CHECK`。**停录延迟 = 一轮调度**（生产 `loop_time_seconds` 默认 180 → 最多拖 ~3 分钟，别当成「到点秒停」）；另外 `_handle_recording_finished` 会先把 `status_info` 写成 `MONITORING`，要等下一轮守卫才回到 `NOT_IN_SCHEDULED_CHECK`（卡片最长显示 3 分钟「监控中」，纯文案，不影响文件）
- **主播主页跳转（`app/core/platforms/anchor_profile.py` + `GET /api/recordings/{rec_id}/profile-url`）**：`live.douyin.com/<web_rid>` 里只是房间号，主页是 `www.douyin.com/user/<sec_uid>`，**sec_uid 不在房间页里**，只能取 room enter 原始返回（`fetch_web_stream_data(process_data=False)`）的 `data.user.sec_uid`（与有效性检测同一接口，实测 2.4s；命中缓存 0.00s）；B 站同理，`live.bilibili.com/<room_id>` → `room/v1/Room/get_info` 的 `data.uid` → `space.bilibili.com/<uid>`；其它平台房间页就是主播页，直接返回原 URL（`kind:room`，不发请求）。两个坑：① **判平台别用 `get_platform_handler()`**——它的实例缓存键不含平台类，先建过的 douyin 实例会被后面所有 URL 复用（实测 bilibili/huya 地址都返回 `douyin`），要用 `PlatformHandler.get_registered_patterns()` + `re.search`；② 前端「打开主页」必须先同步 `window.open("about:blank")` 再 `tab.location.href = url`，`await` 之后再 `window.open` 会被浏览器当非用户手势拦掉；解析失败必须降级成直播间地址，否则入口点不动。生产实测（2026-11-25 部署后）：缓存命中 0.03s、冷解析 0.37–0.89s；但**容器刚重启的首轮检测窗口内**（60 个监控任务齐发）会吃满 `PROFILE_URL_TIMEOUT=20s` 降级成直播间地址——不是解析本身慢（容器内无节奏门直接调 `resolve_profile_url` 只要 0.48s），是早高峰抢不到节奏门，所以降级路径必须保住（宁可开直播间也别点不动）
  - **点播放「有时候很久」是在排队，不是抖音慢**（2026-11 修，30.4s → 1.7~4.7s）：两个叠加原因。①`FollowingStore.stream()` 原来拿 store 主锁，而主锁被 `following_page` 的游标链长期占着（一个逻辑页最多 30 个接口页，每页都过节奏门）——翻第 5 页期间点播放实测等 **15.2s**，上游本身只要 0.3s。现在取流不拿主锁（缓存读写都在 await 之间原子完成），只对同一 (房间, 档位) 做 single-flight（连点/失败自动重取共用一次上游调用，`asyncio.shield` 保证调方取消不牵连别人）。②节奏门的并发名额是**排队等门期间就持着的**，而 `asyncio.Semaphore` 是 FIFO：一轮 ~170 个监控任务排满 3 个名额后，交互请求排在整条队尾（实测 **170s**）。改成交互档用独立的 `interactive_semaphores`（`PrioritySemaphore`，`INTERACTIVE_CONCURRENT=2`），互不占位；`_slot_dispenser` 也改成「**先睡够间隔、再取排队者**」，否则睡的那 1s 里插进来的 priority 请求只能等下一格。三条都有单测守着（`test_platform_slot.py` / `test_priority_semaphore.py` / `test_douyin_following.py` 的「取流不排关注列表的队」）
  - 取流命中 60s 缓存（`(web_rid, quality)` 为键）时**一次请求都不发**，所以「同一个房间反复点开」是 0 耗时；只有冷启动/换档位/`refresh=true`（播放失败时的自动重取走这条）才真正出网

## Unraid 生产容器更新流程

StreamCap 的生产部署目标是 Unraid 7.x 服务器 **tank**（`192.168.31.139`），容器 `streamcap` 镜像为 `wujiyu115/streamcap:latest`，持久化目录 `/mnt/user/appdata/streamcap/config:/app/config`、下载盘 `/mnt/disk1/adult:/app/downloads`、端口 `6006`。代码推上 main 后 CI 自动构建镜像，但**容器不会自己刷新**，必须手动走一遍下面的流程才算完成。

### 前置条件

- SSH 免密已配：`ssh -i ~/.ssh/id_rsa_nas root@192.168.31.139` 直连，不要密码登录
- GitHub Actions 工作流：`.github/workflows/docker.yml`，`push` 到 main 自动构建并推 `:latest` + `:{sha}` 到 Docker Hub（用 `secrets.DOCKERHUB_USERNAME/TOKEN`）；多架构（`linux/amd64,linux/arm64`）+ QEMU，registry buildcache（`mode=max`）。**耗时看缓存**：层缓存命中 1–2 分钟；改了 Dockerfile / requirements（包在镜像里加了 playwright+chromium 后镜像 2.62GB）导致缓存失效时实测 ~17 分钟（2026-10）。判断「卡住」前先看 run 的 step 明细（`/actions/runs/<id>/jobs` 的 `Build and push` 步骤是否已 completed），别只看 run 的 `status=in_progress`

### 流程（5 步）

1. **本地提交推送**
   ```
   git commit -m "..." && git push origin main
   ```
2. **确认 CI 跑过**
   - 有 `gh`：`gh run list --repo wujiyu115/StreamCap --limit 3` 看最近一次 `completed success`
   - 没 `gh`（未登录）：走未认证 GitHub API `curl https://api.github.com/repos/wujiyu115/StreamCap/actions/runs?per_page=3`，按 `head_sha` 对应本次 commit，看 `status=completed / conclusion=success`
   - **不要只凭本地 `git push` 成功就往下走**——CI 可能编译失败
3. **Unraid 上拉新镜像**
   ```
   ssh -i ~/.ssh/id_rsa_nas root@192.168.31.139 \
     "docker pull wujiyu115/streamcap:latest"
   ```
   输出里看到 `Downloaded newer image` 或新 digest 才算拉到新版本；`Image is up to date` 表示本地就是最新（可能 CI 还没完成、或 tag 没变）
4. **用 Unraid 官方脚本重建容器**（保留 template 里的所有绑定 / 端口 / 环境变量）
   ```
   ssh -i ~/.ssh/id_rsa_nas root@192.168.31.139 \
     "/usr/local/emhttp/plugins/dynamix.docker.manager/scripts/rebuild_container streamcap"
   ```
   这个脚本读 `/boot/config/plugins/dockerMan/templates-user/my-streamcap.xml`，`docker run` 起新镜像、删旧容器、清旧镜像；**严禁**直接 `docker stop + docker run` 拼参数，否则 UI 上的配置变更会丢
5. **启动 + 自检**
   - `streamcap` **不在 autostart 列表**（`/var/lib/docker/unraid-autostart`），`rebuild_container` 会按 Unraid 惯例重建后自动 `stop`，所以第一次跑完 `docker ps -a` 看到 `Exited (137)` 是正常的
   - 启动：`docker start streamcap`，等 30–60s 健康检查
   - 自检：`docker ps --filter name=streamcap` 看 `Up ... (healthy)`；`curl http://localhost:6006/api/recordings` 看任务数（生产 ~170+）与 `is_recording` 字段正常；`docker logs --tail 30 streamcap` 看监控轮询在跑

### 部署前先冻结监控（不是「先停录制」）

`docker stop` 是 SIGKILL，而 mp4 直录**只有优雅收尾才写 moov**（见上面「MP4 直录」那条）——被强杀的分段是裸 `ftyp/free/mdat`，moov 永久丢失，不可播也不可修。所以重建前必须先把录制停下来，且停的方式要对。

**只调 `POST /api/recordings/{id}/stop` 不够**：手动停之后任务仍在监控中，`monitor_post_record_recheck_seconds`（默认 30s）会重新检测，房间还在播就又把录制拉起来。2026-11-23 生产踩过：18:39 停掉「今天我也健康富贵」→ 18:41 又在录 → 紧接着 rebuild，这 2 分钟的文件不可播。

关监控会**连带停掉正在录的**（`stop_monitor_recording` 内部就调 `stop_recording`），所以一条请求就够了：

```bash
# 0) 先存一份部署前快照（出事后能逐条核对），并且**只挑现在开着监控的** id
curl -s localhost:6006/api/recordings > /tmp/rec_before.json
jq -c '[.recordings[] | select(.monitor_status) | .rec_id]' /tmp/rec_before.json > /tmp/frozen_ids.json
echo "要冻 $(jq length /tmp/frozen_ids.json) 条 / 共 $(jq '.recordings|length' /tmp/rec_before.json) 条"
# 1) 关监控 = 停监控 + 停录制，monitor_status 会持久化进 recordings.json
curl -s -X POST localhost:6006/api/recordings/batch-monitor \
     -H 'Content-Type: application/json' -d "{\"ids\":$(cat /tmp/frozen_ids.json),\"enabled\":false}"
# 2) 确认停干净（应为 0），再等几秒让 ffmpeg 收尾（收尾过的分段 ffprobe 能读、atom 有 moov）
curl -s localhost:6006/api/recordings | jq '[.recordings[] | select(.is_recording or .monitor_status)] | length'
# 3) 走上面 5 步 rebuild_container + docker start
# 4) 部署完**只把 /tmp/frozen_ids.json 这份名单**开回来
#    漏了这步 = 冻过的那批静默不监控；拿全部 id 开 = 把用户早先关掉的也一并打开（见下条坑）
curl -s -X POST localhost:6006/api/recordings/batch-monitor \
     -H 'Content-Type: application/json' -d "{\"ids\":$(cat /tmp/frozen_ids.json),\"enabled\":true}"
```

- **别拿「全部任务 id」冻/恢复**（2026-11-24 生产事故）：生产 175 条里只有 59 条开着监控，剩下 116 条是早先关掉的（49 条 `auto_stop_reason=idle_days` 自动停，其余更早停、没记原因）。全量 `enabled:false` 看不出异常（它们本来就关着，`count` 照样报 175），但全量 `enabled:true` 会把这 116 条一起打开：白烧 116 个任务的抖音检测预算，里面房间正播的还会直接开录（当天 4 条不在监控列表里的任务就是被这么拉起来录的）。所以冻之前先按 `monitor_status=true` 过滤，恢复用同一份名单；事后要还原成「未监控」用 `PUT /api/recordings/{id}` 的 `{"monitor_status": false}`（只改字段、不加标题前缀、不触发检测，代价是 `status_info` 会留 `MONITORING` 的陈旧值——前端按 `state` 渲染，`compute_card_state` 里 `not monitor_status` 先判 stopped，显示无碍）
- 隔离环境实测（2026-11-24，3 条任务）：关监控后 `status_info=STOPPED_MONITORING`、`monitor_status=false` 且落盘；之后 75s（跨过 30s 快检窗口）**新增检测 0 次**、`is_recording` 恒 false；`enabled:true` 后立刻恢复检测。机制上监控循环第一行就是 `if not recording.monitor_status or recording.is_recording: continue`
- 最小动作版：只把 `is_recording=true` 的那几条 id 传给 `batch-monitor` 关监控（其余任务没在录，重建不影响它们的文件）——但重建那一瞬间若有房间刚开播被拉起录制，照样丢，170 条任务时每轮都在检测，概率不为零
- 恢复监控时每条任务会立刻 `check_if_live(priority=True)`，170 条要按 `monitor_platform_min_interval_seconds` 匀速放行，前几分钟请求排队属正常，**别去关节奏门**
- 别用 `POST /api/recordings/{id}/monitor` 逐条关（170 条就是 170 个请求）。`batch-monitor` 现在逐条 `await` 真有结果才返回：`count` 只算真正改成功的，对不上的 id 进 `missing`、单条抛错进 `failed`（`ok` 为 false 时前端会弹「批量操作部分未生效」），关完仍建议按上面第 2 步核一眼

### 关键禁忌

- **不要在有任务 `is_recording=True` 时重建**：rebuild 会 `docker stop`（SIGTERM → 升级成 SIGKILL），被强杀的分段**没有 moov、不可播也不可修**。停录制要按上面「部署前先冻结监控」的顺序（单停录制 30s 后会被监控重新拉起）
- **不要绕过 template 用裸 `docker run`**：Unraid 的 Web UI 把用户配置持久化在 XML 里，裸 docker run 出来的容器在 UI 上显示"orphan"，下一次点 Update 会丢配置
- **不要凭"已拉新镜像"就宣布完成**：对比 `docker inspect streamcap --format '{{.Image}}'` 与 `docker images wujiyu115/streamcap:latest --format '{{.ID}}'` 的 image ID 是否一致，确认新镜像已经跑起来
- **重建后 `docker ps` 看不到 streamcap 别慌**：先看 `docker ps -a`，如果 `Exited (137)` 就是 autostart 行为，`docker start` 即可；只有 `Created`（从未跑过）才需要排查 template 或镜像问题

### 配置分层（默认层在镜像里，用户层只存改过的键）

配置有两层，**生效值只在内存里合并，永不落盘**：

| 层 | 位置 | 谁写 | 内容 |
| --- | --- | --- | --- |
| 默认层 | 镜像内 `/app/config_templates/default_settings.json`（开发时 `config/default_settings.json`） | git | 全量键 |
| 用户层 | 挂载卷 `config/user_settings.json` | UI / 手改 | **只有被显式改过的键**（稀疏） |

- `SettingsConfig.user_overrides` 是稀疏用户层（持久化的那份），`SettingsConfig.user_config` 是 `deep_merge(default, overrides)` 的生效字典。业务代码继续读 `user_config`（`StreamManager` 等在构造时按引用捕获它，所以刷新用 `rebuild_effective` 原地 `clear()/update()`，别重新赋值）。
- 只有 `user_overrides` 会被 `save_user_config` 写盘。`app/core/config/layering.py` 里全是纯函数（`deep_merge` / `rebuild_effective` / `apply_patch` / `unset_path` / `strip_defaults` / `config_hash`），改配置语义先看那儿。
- `PUT /api/settings` 收 `{patch, version}`：patch 是**前端 diff 出来的增量**（只含用户这次真正改动的键），`version` 是 `config_hash(user_overrides)`，不匹配返回 409 `err.settingsVersionMismatch`；没带 `patch` 的老前端一律 409 `err.settingsStaleClient`（宁可让旧标签页报错，也不接受整体写回）。
- `DELETE /api/settings/keys/{path}` 从用户层删键（回落到默认值），设置页里"已覆盖"徽章后面的按钮就是它。
- 稀疏性来自**写入路径**（前端只发 diff），不是保存时"把等于默认值的键剔掉"——后者会把"显式设成和默认值相同"和"继承默认值"混为一谈，以后改默认值时前者会被静默跟着改。唯一的例外是一次性迁移。

**所以新增设置项时**：往 `config/default_settings.json` 加键随便加，加错默认值也不会顶掉生产上已有的用户值（那些键在用户层里，合并时优先）。要注意的只有反过来的方向——**改一个用户从没在 UI 上动过的键的默认值，等于给所有部署改行为**，这是有意为之才行。

`app/core/pose/pose_params.py` 的 `DEFAULTS` 是 `default_settings.json` 里 `pose_detection` 的镜像副本，改一处要同步另一处。

#### 一次性迁移（老部署的 user_settings.json 是全量的）

`ConfigManager._migrate_sparse_user_settings` 在启动时跑一次：把等于默认值的键剔掉（这次是有意的有损操作），备份到 `user_settings.json.pre-sparse.bak`，被剔掉的键打日志，然后在 `config/.config_migrations.json` 里记 `sparse_user_settings: true`，不会重复跑。挂载卷里那份历史遗留的 `default_settings.json`（老代码复制过去的，对老键永久停留在首次部署时的值）会被重命名成 `default_settings.json.legacy`，之后默认层只从镜像读。

排查配置问题时看 `GET /api/settings` 的三个字段：`default_settings`（镜像默认层）、`user_overrides`（稀疏用户层）、`user_settings`（合并后的生效值）。

### 回滚

- template 每次更新前备份到 `/tmp/my-streamcap.xml.bak`
- 回滚：`cp /tmp/my-streamcap.xml.bak /boot/config/plugins/dockerMan/templates-user/my-streamcap.xml` + 再跑一遍 `rebuild_container streamcap`
- 指定旧版本：改 template 里 `<Repository>` 为 `wujiyu115/streamcap:<旧sha或旧tag>` 再重建；Docker Hub 上每次 CI 同时推 `:{github.sha}`，可以精确回退到任意一次提交

### 扩展到其他容器

同流程改容器名即可：`rebuild_container <name>`。其他 `wujiyu115/*` 系列（`docknav`、`gamesearch`、`jxpan` 等）都按这套走；第三方镜像（`vaultwarden`、`homeassistant` 等）如果 template 里的 `<Repository>` 是 `:latest`，也能直接 `rebuild_container` 拉新版
