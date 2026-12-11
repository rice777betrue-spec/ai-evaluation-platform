# xy-eval/2 · 常驻真实业务接口候选语义

候选 C2，需双端确认同一散列后实施；不是部署授权。

## 兼容与身份

- Base path `/eval/v2`，所有消息 `wire_version=xy-eval/2`；统一适配器 spec_version / capabilities.versions 仍为 0.1。
- v1 schema/examples 原字节不修改；禁止在 v1 端点添加 v2 字段或把旧文本核心称为完整语音业务。旧报告按执行时版本读取，不依赖当前设备。
- mTLS 与项目/target(binding)/mode/environment 授权不取消。客户端叶 pin 仍属于唯一授权身份；首次设备侧信任/权限配置、到期轮换与撤销是安全管理，不是逐题审批。
- 不要求 window、lease审批文件、approval_reference、问题名单、人工题数或手工 manifest。测试文本只受编码/大小/权限/资源/超时等正常限制。

## 只读发现

| 方法 | 路径 | 语义 |
|---|---|---|
| GET | /capabilities | 当前绑定模式的真实能力；shared_resident；model 不播报 |
| GET | /health | 认证后的服务状态；ready 表示实例与版本可用，不代表已经抢到执行槽 |
| GET | /manifest | 当前现役实例的不可变制品清单，不为查询加载新模型 |
| GET | /manifests/{id} | 历史不可变清单 |
| GET | /profile | 实际执行边界、共享资源、隔离及配置摘要 |
| GET | /requests/{id}, /controls/{id}, /traces/{id} | 原身份原编号查账，不能跨项目或绑定 |

health.ready=true 时 runtime_state=resident，resource_state 可 idle 或 busy；busy 不使认证失效。恢复或未加载时 ready=false，不能拿静态文件宣称 load_verified。service_instance_id 是当前运行服务实例标识，不是测试窗口编号，不由用户填写。状态读取不能产生推理/TTS/硬件动作。

profile 摘要为 SHA256(UTF-8 canonical(profile 整个对象))，v2 明确使用中台 canonical 实现（不假设设备 v1 的 json.dumps 数值表示相同，不改 v1）：按键排序、紧凑JSON、非ASCII原文、数值无指数/无多余尾零。manifest.profile_sha256 必须匹配；profile.prompt_sha256、parameters 必须与 manifest 一致。profile source_sha256 键是发布源内相对路径，不是主机绝对路径；不含私钥、Prompt全文或用户记忆。manifest_id 不可复用为不同内容。

## 会话及请求

- POST /sessions（Idempotency-Key）、POST /sessions/{id}/reset、DELETE /sessions/{id} 沿用 v1 关联及 If-Match generation 规则，4秒HTTP预算，异常原control_id另2秒GET查账，不换键盲重发。
- create/reset/close 仅管理隔离逻辑上下文/测试记忆，不创建/重载/关闭共享 Worker，不隐式关灯；等待追问不持资源槽。
- POST /requests 使用原 request_id 作为 Idempotency-Key。设备授权校验后原子抢占请求槽，忙碌返回明确 resource_busy + not_dispatched；没有预留时不得以 accepted 偷偷排队。
- accepted/dispatched 保留既有持久语义；请求已接受时不能因客户端失联重新执行。中台任务队列与设备原键账本都保留。
- 普通语音 ASR 与评测文本进入同一公共业务段。待唤醒采音可安全让出；已唤醒对话/ASR/播报保持其所有权，评测报告忙碌，不停生产服务、不杀共享模型。
- require_isolation=true。命名空间至少按项目/对象/会话/代际隔离；读写、待确认记忆、缓存、历史和临时音频都不能退回生产用户命名空间。共享对象不等于共享用户上下文。
- 中台对一个多轮任务保留逻辑会话，每轮重新仲裁；数据集用例之间隔离，回归复用已有数据集，无需白名单。

## 取消、超时与资源

POST /requests/{request_id}/cancel，body=cancel_request，Idempotency-Key 是独立 control_id，If-Match 为原会话 generation。所有 body 关联字段必须匹配该身份原请求。返回 202 control（accepted/dispatched）或 200 control终态；GET /controls/{control_id} 查原账。

- cancel 持久记录意图，仅作用于该请求持有的资源；不能停止正常服务、别人的播放或共享模型实例。
- control.completed 表示本取消处理及资源释放已确认；不强行改变先完成的原请求结果。原请求的最终结果仍从 /requests/{id} 获取。
- 无法确认回收时 control 只能 failed/unknown，不把已发cancel当完成。HTTP断线不等于取消；remaining_ms 到期由设备走同一清理路径。
- 协作式取消：已提交共享LLM/TTS SDK的调用必须安全排空，不取消其协程后强杀共享Worker；不重执行，不发送后续语音片段，仅取消本请求拥有的aplay/上下文。4秒是管理HTTP预算，不是SDK排空上限；未排空绝不能声明released。原SDK自身失败按产品既有故障恢复，不是取消路径卸载实例。
- result.resource_state 与 status/effects 分离。已确认释放才为 released；未确认为 recovering/unknown，设备不能授予新的冲突请求。未知硬件效果保留 unknown，不删账本解封、不自动重跑。
- 资源恢复不代表原业务成功，也不能撤销已发生的声音或物理动作。

## 结果与语音证据

result.output 保留原业务/模型文本，不用播报归一化后的文字替换。普通非空 business 成功须 speech.completed，segments=completed_segments>0，并具备对应音频链证据。失败/未知允许保留 partial_error 文本；不能为让评分通过伪报整体成功。

正常“结束对话/待机”等原业务无回复分支可以 status=succeeded/output=null/reply_kind=null，须 speech.not_applicable/reason=standby，trace 必须有 observed/completed 的 xy.voice.standby。不是把任意空回复当成功。模型模式 speech 固定 not_applicable/model_only，禁止业务、记忆、灯控、语音和音频节点。

每个语音段使用从0连续的 segment_index：

| Span | 证据含义 |
|---|---|
| xy.tts.synthesize / speech | 实际调用的区间；text_bytes、backend；不是模型推理时间 |
| xy.audio.artifact / audio | 已验证完整WAV的片段；samples/rate_hz/channels/PCM摘要/PCM bytes；first_segment只用于第0段；不是SDK首采样 |
| xy.audio.playback / audio | started_at=真实aplay进程创建，duration_ms覆盖到退出；completed必须started=true/returncode=0，表示软件播放流程正常结束 |
| xy.voice.standby / voice | 原业务进入待机分支，reason=user/no_speech/asr_empty；不得制造播报 |

Span 间的 segment_index、数量及状态需语义核对，Schema合法不足以证明链完整。speech.completed 数量只能来自完整且成功的对应链，completed_segments不能大于segments；缺少证据不可从summary补造Span。artifact及standby是观察点，duration_ms固定null，started_at为真实观察瞬间，不能捏造0时长。

错误使用tts_error/audio_invalid/playback_error/cleanup_failed或已有原因，未测耗时保持null，不能以0代替未测。

LLM节点的 sdk_prefill_tokens 为可选实测正整数（>=1）；设备未给时省略，不能填0。

所有语音结果 audibility=not_verified；真实扬声器可听性由人工或采音另行验收。灯控的提交/驱动ack也不冒充物理状态测量。语音、硬件证据不应由模型回答推测。

## 中台迁移

配置身份与自动发现的运行快照分离；运行版本变化生成新快照，不要求用户重录连接/认证。不允许正在排队的任务悄悄改成新制品执行；后台校验并给出版本变化原因。旧数据、未知回执和记录保持不变。

规则/DeepEval/统计口径不改。新证据走现有Span和评分材料流程，缺失证据仍是insufficient_evidence。文本、业务执行、语音状态、资源状态分别展示。新路径只在协议明确协商且能力真实满足后开放，不能拿旧profile蒙混。

测试样例全部合成，仅离线合同使用，不发送到真实设备，不作为产品验收证据。

## 数值向量与中台归一化

examples-v2.json中的canonical_vectors是双端散列测试向量。`{"z":-0.0,"a":[1e-8,1.0,"中文"]}`编码为`{"a":[0.00000001,1,"中文"],"z":0}`。拒绝非有限数和重复JSON键。

wire中合法standby output=null。中台适配器为复用统一0.1契约可归一化为空字符串（无文本），同时保留wire_output=null与speech.reason=standby；UI显示待机而非虚构回复。仅在核验对应真实standby Span后使用此归一化。
