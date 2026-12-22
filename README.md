# UnipusGUI · U校园刷课工具 v1.8.2

纯协议实现的 U校园（unipus.cn）学习助手，不驱动浏览器、不装插件。
登录 → 扫描全部课程 → 自己勾选要刷的单元 → 文本/视频走 submitType=2 标记已看，答题节点提交平台标准答案（submitType=1）→ 提交后回读 state.pass 校验。
1.8.0 新增「刷学时（平台计时）」：走平台实时时间线会话（unipusio），按挂机墙钟 1:1 把时长记到选中节点，跑完回读平台学时。
界面布局参照 Welearn-Gui（左侧固定导航 + 运行日志，右侧单列滚动卡片）；界面素材全部打进 exe，离线可用。

> 仅供个人学习交流使用，请勿倒卖或商用；后果自负。

---

## 一、怎么用

1. 双击 `dist/UnipusGUI-v1.8.2.exe`（或 `python app.py`）。
2. **主页 → 登录方式**：Cookie 登录（推荐）或 手机号 + 密码直登；登录后自动扫描课程，并保存最近一次登录态（cookies 存档）。
3. **主页 → 选择课程**：下拉框切换要刷的课程，卡片只显示当前课程的总进度和待刷数量；
   点「选择单元…」弹出单元选择窗（和 Welearn 一样单独弹窗），勾好单元点「确定」生效，默认勾上所有有未完成节点的单元。
4. **主页 → 任务模式 + 底部操作条**：先选「刷完成度（提交节点）」或「刷学时（平台计时）」。
   - 刷完成度：选类型（文本 / 视频 / 答题）、节奏模式（安全 / 标准 / 激进）、要不要本地停留、几路并发，点「开始刷课」。
     答题节点先取整卷标准答案，再以 submitType=1 提交（整卷被拒只重试，不退回标记已看）；文本/视频用标记已看。进度/成功失败/日志实时滚动；跑完自动重新扫描刷新进度。
   - 刷学时：填「每个节点挂机 __ 分钟」，点「读平台学时」可先看当前合计，再点「开始刷课」挂机；所选单元的全部节点（含已完成的）都会计时，跑完自动回读并显示平台学时。
5. **设置页 / 关于页 / 赞助页**：设置页改间隔、重试、上报窗口、每窗口上限、并发、停留系数；关于页给出协议行为说明；赞助页放微信赞赏码和「下次一定」。

三档节奏（执行页一键切）：

| 模式 | 节点间隔 | 每轮批量 | 并发 | 适用 |
|---|---|---|---|---|
| 安全 | 5~9 秒 | 4 个 | 1 路 | 想尽量不惊动平台 |
| 标准 | 2.5~5 秒 | 5 个 | 2 路 | 日常默认 |
| 激进 | 1.2~2.5 秒 | 6 个 | 3 路 | 限频恢复后冲刺，容易被挡 |

命令行也能用：

```bash
python cli.py --cookie data/cookie.json courses          # 我的课程
python cli.py --cookie data/cookie.json plan --course COURSE_ID   # 课程结构与待刷节点
python cli.py --cookie data/cookie.json run --course COURSE_ID --dry-run   # 只看要刷什么
python cli.py --cookie data/cookie.json run --course COURSE_ID --mode standard   # 真刷
python cli.py --cookie data/cookie.json run --course COURSE_ID --only-study      # 只补学时
```

---

## 二、实测打通的接口

| 用途 | 接口 | 说明 |
|---|---|---|
| SSO 登录 | `POST sso.unipus.cn/sso/login` | AES+SM2 混合加密密码，拿 `open_id`、`refresh_token` |
| 用户信息 | `uai.unipus.cn/api/account/user/info` | 数据在 `value` |
| 我的课程 | `uai.unipus.cn/api/cmgt/course/my/bookshelf` | 书架课程 |
| 整课进度 | `ucontent.unipus.cn/course/api/v2/course_progress/{course}/{openid}/default` | 数据在 `rt`，含 `publish_version` |
| 单元进度 | 同上 + `/{unit}` | 每个节点的 `state.pass` |
| 节点内容 | `ucontent.unipus.cn/course/api/v3/content/{course}/{group}/default` | AES 解密出题干/选项/字幕 |
| **答案与解析** | `ucontent.unipus.cn/course/api/v3/answer/{course}/{group}` | 返回每题的 `answers` 标准答案 + `analysis` 解析，同样 AES 加密 |
| 上报 | `ucontent.unipus.cn/course/api/v3/newExploration/submit` | 见下 |

上报 body 关键字段（少一个就报错）：

```json
{ "openId": "...", "courseId": "course-v2:...", "version": 105041,
  "groupId": "...", "group_id": "...",
  "submitType": 2, "hideLoading": true,
  "quesDatas": [ { "instanceId": "题目id",
                   "answer": "<该题节点 JSON 字符串>",
                   "context": "{\"state\":\"submitted\",\"duration\":0,\"playTimes\":{},\"version\":1}",
                   "contextVersion": 1, "answerVersion": 0 } ],
  "isCompleted": [true], "thirdPartyJudges": "[]" }
```

踩过的坑：

- `course` 必须是带 `course-v2:` 前缀的 `instanceId`，少前缀一律返回「没有权限」。
- 不带 `version`（课程进度的 `publish_version`）会返回 `{"code":3,"msg":"version is nil"}`。
- `quesDatas` 的 `answer` 必须是**题目节点整段 JSON 字符串**；传 `{"value":["A"]}` 这种简写会 `HTTP 400 无效的请求参数`。
- `uai` 的返回包在 `value`，`ucontent` 在 `rt`，不是同一个字段。
- `X-Annotator-Auth-Token` 是固定密钥本地签名，不需要浏览器抓。

---

## 三、答题「直接上报我已答对」

答题节点（task）走浏览器同款的做卷提交：

1. `GET /course/api/v3/answer/{course}/{group}` 拿到整卷解析：返回数组每项的 `id` 对应内容接口里元素的 **`quesId`**，`content` 才是带 `answers` 的答案题目树，子题按 `children` 下标对齐。
2. `submitType=1`、`quesDatas` 按元素顺序**整组**组装 `answer/context/answerVersion`（单词表这类没有子题的元素也要放进去占位，少一个平台就报 `index out of range`）；`thirdPartyJudges` 每道作答子题一条（带 `value/question_type/reply_type/versions`），学习类元素（category=0、Discussion、RichTextRead）不进 `isCompleted`/`thirdPartyJudges`；题干留空的主观题补占位文本。
3. 平台判题后回读进度接口 `state.pass`，`pass=1` 才算成功。

> **1.8.2 修的低分 bug**：以前 `answer_key` 只在答案顶层节点找 `answers`，按元素 `id` / 子题 `id` 匹配，实际上子题没有 `id`、标准答案藏在 `content` 树里。结果整卷提交的都是兜底答案（单选全填 A、主观题填占位文本、其余空着），题目能过（`min_score_pct=0` 时 `pass=1`）但得分很低。现在按 `quesId` + `children` 下标取标准答案；多选/排序取全部答案。实测未做过的新题 `u3g251`：4/4 全对，`scorePct=1`，学习详情 Unit 3 首次出现成绩 3.4、总成绩 12.5→13.1。

实测：unit1 的 12 元素卷（1 个单词表 + 11 题）修复后 `code=0`，`pass` 0→1；整卷被拒时不再退回 `mark_seen`（任务节点退回也判不过，只会白占配额）。只有整组全是学习内容时由 `graded_payload` 返回 `submitType=2`。文本/视频节点始终用 `submitType=2`。

---

## 四、学时怎么算（1.8.0 实测打通）

平台学习记录里的「学习时长」由学习页的**实时时间线会话**记账，不走 submit 上报：

- 学习页连接 `wss://ucontent.unipus.cn/unipusio/?uuid={openId}&token={annotator_token}&EIO=3&transport=websocket`；
- 命名空间 `/userActivities`，发 `42/userActivities,0["start",{...}]`：
  `module`=叶子 id，`moduleGroup`=课程 id，`client`=`pc`，`url`=`https://ucontent.unipus.cn/_explorationpc_default/pc.html#/{cid}/`，
  `tag1`=unitId，`tag2`=树路径第 3 层，`tag3`=`{"microBlock":"{unit}/{tag2}","version":"1","source":"ucontent"}`，`timer`=毫秒。
- 客户端每 15 秒发一次 `2`（ping），服务端回 `3`；会话保持到 stop 或断开。
- 服务端按会话墙钟给该叶子记 `duration`（秒），十几秒后入账。回读接口：
  `GET https://uai.unipus.cn/api/tla/learningDetail/studyRecord/unitTaskSituation?nodeId={unitId}&id={tutorialId}&appUserId={appUserId}&ssoId={openId}`
  返回 `value.list` 的树里 `role=group` 节点的 `duration`。
- 实测：单节点挂 20 秒 → 平台 +21 秒；GUI 里 2 个节点各 15 秒 → 成功 2/2，回读总学时增加。
- **并发不叠加**：实测 4 路 30 秒合计约 +36 秒（单路 20 秒 +21 秒），平台按账号墙钟记账，多路只是同时给多个节点记时长。

**以前的坑（1.4–1.7）**：

- 把 `duration=600`、`playTimes` 塞进 submit 上报 → 平台判通过但 `duration` 仍是 0；`tla/courseStudy` 是班级课报表，个人课没有。
- 旧版「刷学时（本地停留）」只是本地倒计时、一个请求都不发，**不代表平台学时**；叫法已在 1.8.0 改为「提交后本地停留（不计学时）」。
- 每 60 秒重发 `submitType=2` 当心跳既不会涨学时，还会触发 503 和限频（1.5.0 已去掉）；平台 502/503/504 现在按 2s/4s/8s 自动退避重试。
- 想只挂本地停留不提交节点，勾「只停留（不提交节点）」。

---

## 五、限频与节奏

- 上报接口有硬限频：**约 5 分钟内只放 6 个**。第 7 个开始返回 `600001` / `600002`，实测要等 **300 秒**才恢复。
  读接口（进度、内容、答案）不受限。
- 1.6.0 起按**滑动窗口**记账：每次真正发出提交才占一个配额，失败/重试/重启都不白占；窗口记录同步到 `data/submit_log.json`，关掉程序再开也认得还在冷却。
- 「并发」不是突破限频，只是把等待时间拿去准备别的节点；窗口满了整队一起等。
- 284 个节点按每 5 分钟 6 个算，约 4 小时；想快只能减少节点（勾单元时挑着来）。

---

## 六、平台怎么检测 / 有没有回退

从进度接口能直接读到的风控/状态字段（2026-12-15 实测，旧账号）：

| 字段 | 实测值 | 含义 |
|---|---|---|
| `flag` | `{"sdk":0,"lastSubmit":0}` | 平台记录的上报标记，`sdk` 一直为 0 |
| `strategy` / `no_strategy` | 0 / 1 | 课程未启用强制学习策略 |
| `lcs` / `nad` / `ntc` / `rms` | 1 / 1 / 1 / true | 课程级学习控制开关（与是否允许直接标记完成有关） |
| `publish_version` | `105041` | 内容版本号，也是每次上报的乐观锁；不匹配就被拒 |
| `leaf.state` | `pass/pass2/perm` | 每个节点三个独立标记；我们提交后 `pass` 与 `pass2` 同时变 1 |
| `leaf.duration` | 全程 `0` | 观看时长没有被累加——平台只记「通过」，不记「看了多久」 |
| `test` | 1 | 测试环境标记 |

实际拦过我们的只有两道：**身份/权限校验**（`course-v2:` 前缀、`openId` 绑定）和**频率限制**（`600001` / `600002`）。没有遇到验证码、设备指纹、行为轨迹类校验；`X-Annotator-Auth-Token` 是固定密钥本地签名，不是服务端挑战。

**回退复核**：2026-12-13 收工 156/230（第 2、7 单元满，第 6 单元 8/38）→ 2026-12-15 23:58 重新扫描仍是 156/230，各单元逐个一致，`publish_version` 未变。两天观察期内没有回退、没有清零。

需要说清楚的是：这只是**两天内、客户端可见层面的观察结果**。平台后端是否会在教师导出成绩、人工抽检或批量巡检时重算，从接口里看不出来；也不能排除 `flag.sdk` 这类字段之后被用于识别异常提交。

---

## 七、已知限制

1. **答题明细是否落库未验证**：提交带标准答案后 `pass=1`，但 `/api/mobile/user_module/{course}/{group}` 回读是 `data not exist`，教师端能不能看到逐题答案还没确认。
2. **学时按墙钟 1:1**：挂多久记多久（实测 20 秒 +21 秒），并发不叠加；刷学时模式只维持会话，不伪造时长。
3. **首次成绩不可改**：学习要求写「成绩统计方式：首次成绩」；实测对已判分的 `u1g75` 用标准答案重交，`ucontent` 的 `record_grade` 从 0.375 变 1.0，但学习详情里 Unit 1 仍是 44.6、总成绩仍是 12.5，重交不会刷新首次成绩。清空学习记录（`learningDetail/studyRecord/clearState`）需要教师端权限 `learningDetail:recordModify`，学生账号没有。脚本只能保证**之后首次提交**的单元拿到高分。
4. **班级课程**：书架课程能正常扫到（新测试账号 5 门）；`cmgt` 的班级课程接口返回空，学校若把课挂在班级下可能扫不到。
5. **单账号**：可保存多个 Cookie 手动切换，没做多账号并发，也没做定时任务。

---

## 八、目录结构

```
app.py                 GUI 主程序（CustomTkinter，深海藏蓝 + 柔金）
ui_assets.py           界面素材加载 + 帧动画（CTkImage 轮播）
assets/                本地素材：Q 版角色帧（登录页、课程页各一处）
cli.py                 命令行
build.py               一键打包 exe（素材打进 exe）
unipus/
  auth.py              账号密码登录 + Cookie 导入 + token 刷新
  api.py               全量接口封装（进度/内容/答案/上报/限频异常）
  content.py           AES 解密节点内容
  scan.py              课程/单元/节点扫描与统计
  study.py             刷学时：课程树、unipusio 计时会话、平台学时回读
  runner.py            执行器（三档节奏、并发、本地停留、直接标记已看）
  store.py             配置与账号持久化（data/）
  crypto.py            AES / SM2 / 签名
  __init__.py          版本号单源
tests/
  test_graded_payload.py  离线测试：整卷占位 / 学习类过滤 / 多选拼接
  test_study_helpers.py   离线测试：课程树展平取 tag2 / 学时回读解析
```

## 九、离线测试

不用联网、不用账号，随时可跑（pytest 和直接运行两种方式都行）：

```
python -m pytest -q tests
python tests/test_graded_payload.py
python tests/test_study_helpers.py
```

覆盖：12 元素卷里单词表占位后 11 道题顺序不错位；整卷只有单词表时按 `submitType=2` 提交；多选 `value` 用逗号拼接；课程树叶子展平（跳 link、tag2 取第 3 层）；学时回读树的 duration 解析。
